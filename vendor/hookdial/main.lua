-- hookdial: sliders for mpv shader parameters, and hot reload. See docs/spec.md section 5.8.
-- The only controller: it owns the state and is the only module that calls side effects.

local mp = require("mp")
local utils = require("mp.utils")
local input = require("mp.input")

local params = require("params")
local opts = require("opts")
local model = require("model")
local presets = require("presets")
local errors = require("errors")
local reload = require("reload")
local info = require("info")
local ui_osd = require("ui_osd")
local api = require("api")

local o = {
    watch = false,
    poll_interval = 0.5,
    recompile_delay = 0.15,
    defines = "auto",
    copy_dir = "",
    shader_dir = "~~/shaders",
    picker_info = true,
    font_size = 22,
    max_rows = 18,
}
require("mp.options").read_options(o, "hookdial")
if o.defines ~= "auto" and o.defines ~= "always" and o.defines ~= "never" then
    mp.msg.warn("defines must be auto, always or never; using auto")
    o.defines = "auto"
end

local PRESETS_FILE = "~~/script-opts/hookdial-presets.json"

local r = reload.new({
    mp = mp,
    utils = utils,
    dir = o.copy_dir,
    session = utils.getpid(),
    interval = o.poll_interval,
})

local state = {
    m = nil, -- the model; nil until the first load
    shaders = {}, -- { path, source, text, loaded } per glsl-shaders entry; loaded = text mpv has
    baseline = {}, -- the user's own glsl-shader-opts entries
    written = nil, -- the glsl-shader-opts string hookdial last set
    ours = {}, -- hookdial's own entries in that string
    opts_seen = nil, -- the property value the baseline was last computed from
    status = {}, -- source -> { status, message }, survives rebuilds
    failed_text = {}, -- source -> { text -> message } for texts that failed (no error comes twice)
    selected = 1,
    selected_id = nil,
    footer_error = nil,
    debounce = {}, -- shader index -> { timer, opts, rewrite, ids }
    store = nil, -- presets store, read on first use
    console = false, -- the console is asking something; the menu reopens when it closes
    early = {}, -- vo/ error messages logged before the first load; nil after it
    publishing = false, -- another script asked for user-data/hookdial/shaders (docs/api.md)
}

local ui

-- Helpers ------------------------------------------------------------------------------------

local function current_vo()
    return mp.get_property("current-vo") == "gpu" and "gpu" or "gpu-next"
end

local function shader_list()
    return mp.get_property_native("glsl-shaders") or {}
end

local function view()
    local rows = state.m and state.m:rows() or {}
    if state.selected_id then
        for i, row in ipairs(rows) do
            if row.id == state.selected_id then
                state.selected = i
                break
            end
        end
    end
    if not rows[state.selected] or not rows[state.selected].selectable then
        state.selected = model.next_selectable(rows, math.max(1, math.min(state.selected, #rows)), 0)
    end
    state.selected_id = rows[state.selected] and rows[state.selected].id or nil
    local footer = {}
    if state.note then
        footer[#footer + 1] = state.note
    end
    if r:is_watching() then
        footer[#footer + 1] = "hot reload on"
    end
    if state.footer_error then
        footer[#footer + 1] = state.footer_error
    end
    return { title = "hookdial", rows = rows, selected = state.selected, footer = table.concat(footer, "  ·  ") }
end

-- user-data/hookdial/shaders, kept current while another script has asked for it.
local function publish_shaders()
    if state.publishing and state.m then
        mp.set_property_native("user-data/hookdial/shaders", api.snapshot(state.m, state.shaders))
    end
end

local function refresh()
    if ui and ui:is_open() then
        ui:update(view())
    end
    publish_shaders()
end

-- A short message for the user. With the menu open it goes in the menu's footer for a few
-- seconds: mpv's own OSD message would be drawn over the panel, both being at the top left.
-- With the menu closed it is an OSD message, kept as the note too, so that a menu reopening
-- after a console (reopen) takes it over and clears the OSD line.
local NOTE_SECONDS = 4
local function say(text)
    local id = {}
    state.note, state.note_id = text, id
    if ui and ui:is_open() then
        refresh()
    else
        mp.osd_message("hookdial: " .. text)
    end
    mp.add_timeout(NOTE_SECONDS, function()
        if state.note_id == id then
            state.note, state.note_id = nil, nil
            refresh()
        end
    end)
end

-- Recomputes the user's own entries when glsl-shader-opts changed from outside: the current
-- list minus the entries hookdial last wrote. Where one of those hides a user entry with the
-- same key (mpv keeps one entry per key), the user's entry is carried over from the old
-- baseline. Returns true when the baseline changed.
local function sync_baseline()
    local current = mp.get_property("glsl-shader-opts", "")
    if current == state.written or current == state.opts_seen then
        return false
    end
    local list = opts.parse_list(current)
    if state.written and opts.same(list, opts.parse_list(state.written)) then
        return false
    end
    local ours = {}
    for _, e in ipairs(state.ours) do
        ours[e.key] = e.value
    end
    local base = {}
    for _, e in ipairs(list) do
        if ours[e.key] ~= nil and ours[e.key] == e.value then
            for _, b in ipairs(state.baseline) do
                if b.key == e.key then
                    base[#base + 1] = b
                end
            end
        else
            base[#base + 1] = e
        end
    end
    state.baseline = base
    state.opts_seen = current
    return true
end

local function apply_opts()
    sync_baseline() -- never write over a change made from outside
    local ours = state.m:opts_entries()
    local s = opts.build(state.baseline, ours)
    state.ours = ours
    if s ~= state.written then
        state.written = s
        mp.set_property("glsl-shader-opts", s)
    end
end

local function error_shaders()
    local list = {}
    for i, sh in ipairs(state.shaders) do
        local text = sh.loaded or sh.text
        list[i] = {
            name = opts.shader_name(sh.path),
            source = sh.source,
            text = text,
            parse = text and params.parse(text) or { params = {}, defines = {}, errors = {} },
        }
    end
    return list
end

local collector = errors.new({}, mp.get_time)

local function restore_status()
    for i, sh in ipairs(state.shaders) do
        local st = state.status[sh.source]
        state.m:set_status(i, st and st.status or nil, st and st.message or nil)
    end
end

-- Keeps a source's failing texts with their messages, a few per source: enough for an edit
-- undone and redone, without holding every broken draft of a long session.
local MAX_FAILED = 8
local function remember_failure(source, text, message)
    local known = state.failed_text[source]
    if not known then
        known = { order = {} }
        state.failed_text[source] = known
    end
    if known[text] == nil then
        known.order[#known.order + 1] = text
        if #known.order > MAX_FAILED then
            known[table.remove(known.order, 1)] = nil
        end
    end
    known[text] = message
end

-- Writes a new copy of shader i with its current #define values and swaps it in.
local function write_copy(i)
    local sh = state.shaders[i]
    if not sh or not sh.text then
        return
    end
    local dv = state.m:define_values(i)
    local text = dv and params.rewrite_defines(sh.text, dv) or sh.text
    if text == sh.loaded then
        return -- mpv has this text already; swapping to the same list would change nothing
    end
    local path, err = r:copy(sh.source, text)
    if not path then
        mp.msg.error("cannot write a shader copy: " .. tostring(err))
        state.footer_error = "cannot write a shader copy (see copy_dir)"
        return
    end
    if r:swap(i, path, sh.path) then
        sh.path, sh.loaded = path, text
        -- libplacebo reports a failing text once; the same text again fails without a word, so a
        -- return to it (F5, or values set back) gets the failure it had.
        local message = (state.failed_text[sh.source] or {})[text]
        if message then
            state.status[sh.source] = { status = "failed", message = message }
            state.m:set_status(i, "failed", message)
        else
            state.status[sh.source] = nil
            state.m:set_status(i, nil)
        end
        collector:set_shaders(error_shaders())
    else
        r:prune() -- the copy never made it into the list
    end
end

-- Debounced changes ----------------------------------------------------------------------------

local function flush_shader(i)
    local d = state.debounce[i]
    if not d then
        return
    end
    state.debounce[i] = nil
    if d.timer then
        d.timer:kill()
    end
    for id in pairs(d.ids) do
        state.m:set_pending(id, false)
    end
    if d.opts then
        apply_opts()
    end
    if d.rewrite then
        write_copy(i)
    end
    refresh()
end

local function flush_all()
    local list = {}
    for i in pairs(state.debounce) do
        list[#list + 1] = i
    end
    for _, i in ipairs(list) do
        flush_shader(i)
    end
end

-- Acts on a model Change for shader i caused by row id (nil for whole-shader changes).
local function handle(change, i, id)
    if not change then
        return
    end
    if not change.recompile then
        if change.opts then
            if state.debounce[i] then
                flush_shader(i) -- applies opts too, without writing a pending value early
            else
                apply_opts()
            end
        end
        return
    end
    local d = state.debounce[i] or { ids = {} }
    state.debounce[i] = d
    d.opts = d.opts or change.opts
    d.rewrite = d.rewrite or change.rewrite ~= nil
    if id then
        d.ids[id] = true
        state.m:set_pending(id, true)
    end
    if d.timer then
        d.timer:kill()
    end
    d.timer = mp.add_timeout(o.recompile_delay, function()
        flush_shader(i)
    end)
end

-- Loading --------------------------------------------------------------------------------------

local function start_watch()
    local sources = {}
    for i, sh in ipairs(state.shaders) do
        sources[i] = { source = sh.source, text = sh.text }
    end
    r:watch(sources, function(i, text)
        local sh = state.shaders[i]
        if not sh then
            return
        end
        flush_shader(i)
        sh.text = text
        state.m:reload_shader(i, text)
        write_copy(i)
        apply_opts()
        refresh()
    end)
end

-- Reads every shader file and rebuilds the model, keeping current values by source file.
local function rebuild()
    local old_baseline = state.baseline
    sync_baseline()
    flush_all()
    -- Keep the values the user changed (not ones sitting at a default), by source file.
    local keep = {}
    if state.m then
        for _, row in ipairs(state.m:rows()) do
            if row.changed and (row.kind == "param" or row.kind == "define") then
                local sh = state.shaders[row.shader]
                local k = keep[sh.source] or { name = opts.shader_name(sh.path), params = {}, defines = {} }
                keep[sh.source] = k
                local values = state.m:values(row.shader)
                if row.kind == "param" then
                    k.params[row.name] = values.params[row.name]
                else
                    k.defines[row.name] = values.defines[row.name]
                end
            end
        end
    end
    state.shaders = {}
    for i, path in ipairs(shader_list()) do
        local source = r:source_of(path)
        local text = r:read(source)
        local loaded = r:is_ours(path) and r:read(path) or text
        state.shaders[i] = { path = path, source = source, text = text, loaded = loaded }
    end
    state.m = model.new({ defines = o.defines, vo = current_vo() })
    state.m:load(state.shaders, state.baseline)
    for i, sh in ipairs(state.shaders) do
        local values = keep[sh.source]
        if values and sh.text then
            -- A param whose value the user set anew in glsl-shader-opts takes the user's value.
            for name in pairs(values.params) do
                if
                    opts.effective(state.baseline, values.name, name) ~= opts.effective(old_baseline, values.name, name)
                then
                    values.params[name] = nil
                end
            end
            local change = state.m:apply(i, (presets.fit(values, state.m:schema(i))))
            -- A hookdial copy in glsl-shaders already has these #defines; an original path
            -- (the list was replaced from outside) needs a new copy. opts are set below.
            if change and change.rewrite and not r:is_ours(sh.path) then
                write_copy(i)
            end
        end
    end
    restore_status()
    collector:set_shaders(error_shaders())
    if state.early then
        -- Errors logged before the first load: map them now that the texts are known.
        local early = state.early
        state.early = nil
        local events = {}
        for _, msg in ipairs(early) do
            for _, e in ipairs(collector:feed(msg)) do
                events[#events + 1] = e
            end
        end
        for _, e in ipairs(collector:flush()) do
            events[#events + 1] = e
        end
        state.on_error_events(events)
    end
    apply_opts()
    if r:is_watching() then
        start_watch()
    end
    publish_shaders()
end

-- Errors ---------------------------------------------------------------------------------------

-- mpv logs a failing shader's error again on every rebuild; hookdial warns once per text
-- (the set is cleared when it gets large, so the log can't stay silent for good).
local warned, nwarned = {}, 0

local function on_error_events(events)
    local changed = false
    for _, e in ipairs(events) do
        -- expected: vo=gpu rejecting a shader the menu already marks "needs vo=gpu-next".
        if not e.expected then
            local text = errors.format(e)
            if not warned[text] then
                if nwarned >= 200 then
                    warned, nwarned = {}, 0
                end
                warned[text], nwarned = true, nwarned + 1
                mp.msg.warn(text)
            end
            mp.set_property_native(
                "user-data/hookdial/last_error",
                { shader = e.shader, line = e.line, message = e.message, text = text }
            )
            if e.source then
                state.status[e.source] = { status = "failed", message = text }
                for i, sh in ipairs(state.shaders) do
                    if sh.source == e.source then
                        remember_failure(e.source, sh.loaded or sh.text, text)
                        if state.m then
                            state.m:set_status(i, "failed", text)
                        end
                    end
                end
            else
                state.footer_error = text
            end
            changed = true
        end
    end
    if changed then
        refresh()
    end
end
state.on_error_events = on_error_events

local EARLY_MAX = 2000
local flush_timer
mp.enable_messages("error")
mp.register_event("log-message", function(msg)
    if msg.prefix:sub(1, 3) ~= "vo/" then
        return
    end
    if state.early then
        if #state.early < EARLY_MAX then
            state.early[#state.early + 1] = { prefix = msg.prefix, level = msg.level, text = msg.text }
        end
        return
    end
    on_error_events(collector:feed(msg))
    if flush_timer then
        flush_timer:kill()
    end
    flush_timer = mp.add_timeout(0.1, function()
        on_error_events(collector:flush())
    end)
end)

-- Presets file ---------------------------------------------------------------------------------

local function presets_path()
    return mp.command_native({ "expand-path", PRESETS_FILE })
end

local function load_store()
    if state.store then
        return state.store
    end
    local text = r:read(presets_path())
    local tbl = text and utils.parse_json(text) or nil
    local store, warnings = presets.from_table(tbl)
    for _, w in ipairs(warnings) do
        mp.msg.warn("presets: " .. w)
    end
    state.store = store
    return store
end

local function save_store()
    local path = presets_path()
    if not reload.is_absolute(path) then
        return false, "mpv has no config folder (started with --no-config?)"
    end
    -- ~~/script-opts does not exist in many installs.
    local dir_ok, derr = r:ensure_dir(path:match("^(.*)[/\\][^/\\]*$"))
    if not dir_ok then
        return false, derr
    end
    local json, err = utils.format_json(presets.to_table(state.store))
    if not json then
        return false, err
    end
    local tmp = path .. ".tmp"
    local f, ferr = io.open(tmp, "wb")
    if not f then
        return false, ferr
    end
    f:write(json)
    f:close()
    os.remove(path) -- Windows can't rename over an existing file
    local ok, rerr = os.rename(tmp, path)
    if not ok then
        return false, rerr
    end
    return true
end

-- Menu -------------------------------------------------------------------------------------------

local function selected_row()
    local rows = state.m and state.m:rows() or {}
    return rows[state.selected]
end

-- user-data/hookdial/open tells other scripts (and the integration suite) whether the menu
-- holds the keyboard.
local function publish_open()
    mp.set_property_native("user-data/hookdial/open", ui ~= nil and ui:is_open())
end

local function reopen()
    state.console = false
    if ui and state.m then
        if state.note then
            mp.osd_message("") -- the note is in the footer now; the OSD line would cover the panel
        end
        ui:open(view())
    end
    publish_open()
end

local function open_menu()
    state.footer_error = nil
    state.note, state.note_id = nil, nil
    rebuild()
    ui:open(view())
    publish_open()
end

local function close_menu()
    if ui and ui:is_open() then
        ui:close()
    end
    publish_open()
end

local function toggle_menu()
    if ui:is_open() then
        close_menu()
    elseif not state.console then
        open_menu()
    end
end

-- Parses what the user typed for row: a number, or an ENUM name or index.
local function parse_input(row, text)
    text = text:match("^%s*(.-)%s*$")
    local schema = state.m:schema(row.shader)
    local p = row.kind == "param" and schema.params[row.name] or nil
    if p and p.enum then
        for _, name in ipairs(p.enum) do
            if name == text then
                return name
            end
        end
        local n = tonumber(text)
        if n and n == math.floor(n) and p.enum[n + 1] then
            return p.enum[n + 1]
        end
        return nil
    end
    return tonumber(text)
end

local function enter_value()
    local row = selected_row()
    if not row or (row.kind ~= "param" and row.kind ~= "define") then
        return
    end
    local source = state.shaders[row.shader].source
    close_menu()
    state.console = true
    input.get({
        prompt = row.label .. " = ",
        default_text = row.value_text,
        submit = function(text)
            input.terminate()
            -- A rebuild while the console was open may have moved the shader: find it again.
            local now
            for _, rw in ipairs(state.m:rows()) do
                local sh = rw.shader and state.shaders[rw.shader]
                if sh and sh.source == source and rw.kind == row.kind and rw.name == row.name then
                    now = rw
                    break
                end
            end
            local value = now and parse_input(now, text)
            if value == nil then
                say("not a valid value for " .. row.label)
            else
                handle(state.m:set(now.id, value), now.shader, now.id)
            end
        end,
        closed = reopen,
    })
end

-- Where the shader read from source is in the list now. A preset console remembers the shader's
-- source, not its index: a rebuild while the console is open (watch on, or glsl-shaders changed
-- elsewhere) can remove it or move it. Returns its index, or nil and a message for the user.
local function shader_now(source, name)
    for j, sh in ipairs(state.shaders or {}) do
        if sh.source == source then
            return j
        end
    end
    return nil, name .. " is no longer loaded"
end

-- Preset actions on shader i, shared by the menu and the script messages. Each returns
-- ok and a message for the user (nil when there is nothing to say).
local function save_preset(i, preset)
    local name = opts.shader_name(state.shaders[i].path)
    local ok, err = pcall(presets.put, load_store(), name, preset, state.m:values(i))
    if not ok then
        return false, (tostring(err):gsub("^.-:%d+: ", ""))
    end
    local saved, serr = save_store()
    if not saved then
        return false, "cannot write presets: " .. tostring(serr)
    end
    return true, "saved preset " .. preset:match("^%s*(.-)%s*$")
end

local function load_preset(i, preset)
    local name = opts.shader_name(state.shaders[i].path)
    local values = presets.get(load_store(), name, preset)
    if not values then
        return false, "no preset " .. preset .. " for " .. name
    end
    local fitted, skipped = presets.fit(values, state.m:schema(i))
    handle(state.m:apply(i, fitted), i, nil)
    if #skipped > 0 then
        return true, string.format("%d value(s) in the preset did not fit", #skipped)
    end
    return true
end

local function delete_preset(i, preset)
    local name = opts.shader_name(state.shaders[i].path)
    if not presets.remove(load_store(), name, preset) then
        return false, "no preset " .. preset .. " for " .. name
    end
    local saved, serr = save_store()
    if not saved then
        return false, "cannot write presets: " .. tostring(serr)
    end
    return true, "deleted preset " .. preset
end

local function preset_save()
    local row = selected_row()
    if not row or not row.shader then
        return
    end
    local source = state.shaders[row.shader].source
    local name = opts.shader_name(state.shaders[row.shader].path)
    close_menu()
    state.console = true
    input.get({
        prompt = "Save preset for " .. name .. ": ",
        submit = function(text)
            local now, msg = shader_now(source, name)
            if now then
                msg = select(2, save_preset(now, text))
            end
            say(msg)
            input.terminate()
        end,
        closed = reopen,
    })
end

local function preset_load()
    local row = selected_row()
    if not row or not row.shader then
        return
    end
    local source = state.shaders[row.shader].source
    local name = opts.shader_name(state.shaders[row.shader].path)
    local names = presets.names(load_store(), name)
    if #names == 0 then
        say("no presets for " .. name)
        return
    end
    close_menu()
    state.console = true
    input.select({
        prompt = "Load preset for " .. name .. ":",
        items = names,
        submit = function(index)
            local now, msg = shader_now(source, name)
            if now then
                msg = select(2, load_preset(now, names[index]))
            end
            if msg then
                say(msg)
            end
        end,
        closed = reopen,
    })
end

local function preset_delete()
    local row = selected_row()
    if not row or not row.shader then
        return
    end
    local source = state.shaders[row.shader].source
    local name = opts.shader_name(state.shaders[row.shader].path)
    local names = presets.names(load_store(), name)
    if #names == 0 then
        say("no presets for " .. name)
        return
    end
    close_menu()
    state.console = true
    input.select({
        prompt = "Delete preset for " .. name .. ":",
        items = names,
        submit = function(index)
            local now, msg = shader_now(source, name)
            if now then
                msg = select(2, delete_preset(now, names[index]))
            end
            say(msg)
        end,
        closed = reopen,
    })
end

-- True when glsl-shaders no longer matches what the model was built from.
local function stale()
    if not state.m then
        return true
    end
    local list = shader_list()
    if #list ~= #state.shaders then
        return true
    end
    for i, path in ipairs(list) do
        if state.shaders[i].path ~= path then
            return true
        end
    end
    return false
end

local function set_watch(on)
    if on and not r:is_watching() then
        if stale() then
            rebuild()
        end
        start_watch()
    elseif not on and r:is_watching() then
        r:unwatch()
    end
    mp.set_property_native("user-data/hookdial/watching", r:is_watching())
    if not (on and ui and ui:is_open()) then -- the open menu's footer already says "hot reload on"
        say("hot reload " .. (on and "on" or "off"))
    end
    refresh()
end

local function reload_all()
    if stale() then
        rebuild()
    end
    for i, sh in ipairs(state.shaders) do
        local text = r:read(sh.source)
        if text then
            flush_shader(i)
            sh.text = text
            state.m:reload_shader(i, text)
            r:loaded(i, text)
            write_copy(i)
        end
    end
    apply_opts()
    refresh()
end

-- Shader picker --------------------------------------------------------------------------------

-- The glsl-shaders entry for a file the picker lists: shader_dir as written (so ~~ stays
-- portable), then the name relative to it.
local function shader_entry(rel)
    return (o.shader_dir:gsub("[/\\]+$", "")) .. "/" .. rel
end

-- A path in a form two spellings of one file share: expanded, made absolute against mpv's
-- working folder (a relative shader_dir or glsl-shaders entry is read from there), forward
-- slashes, and on Windows without case.
local WINDOWS = package.config:sub(1, 1) == "\\"
local function same_file_key(path)
    local p = r:expand(path)
    if not reload.is_absolute(p) then
        p = utils.join_path(utils.getcwd() or "", p)
    end
    p = p:gsub("\\", "/"):gsub("/%./", "/"):gsub("/+", "/")
    return WINDOWS and p:lower() or p
end

-- Index of path in glsl-shaders now, or nil: the list may have changed while the console
-- was open.
local function index_in_list(list, path)
    for i, p in ipairs(list) do
        if p == path then
            return i
        end
    end
    return nil
end

-- Changes glsl-shaders through edit(list), which changes the list in place and returns the
-- row id to select, or false to change nothing. Pending values are applied first and the list
-- is read after that: applying a #define swaps in a new copy and deletes the old one, so a list
-- read earlier could name a deleted file. Then rebuilds at once, so the menu reopens on the new
-- list; the observer finds the model current and skips its own rebuild.
local function set_shaders(edit)
    flush_all()
    local list = shader_list()
    local select = edit(list)
    if select == false then
        return false
    end
    mp.set_property_native("glsl-shaders", list)
    rebuild()
    state.selected_id = select
    refresh()
    return true
end

-- What the picker knows about shaders (info.lua, shader-info.json beside this script): read on first
-- use; false when there is none. Files are hashed once per size and time while mpv runs.
local shader_info = nil
local info_keys = {} -- path -> { size, mtime, key }

local function info_suffix(entry)
    if not o.picker_info then
        return ""
    end
    if shader_info == nil then
        local dir = mp.get_script_directory and mp.get_script_directory()
        shader_info = dir and info.load(r:read(utils.join_path(dir, "shader-info.json")), utils.parse_json) or false
    end
    if not shader_info then
        return ""
    end
    local path = r:expand(entry)
    local st = utils.file_info(path)
    if not st or not st.is_file or st.size > info.MAX_BYTES then
        return ""
    end
    local known = info_keys[path]
    if not known or known.size ~= st.size or known.mtime ~= st.mtime then
        local text = r:read(path)
        if not text then
            return ""
        end
        known = { size = st.size, mtime = st.mtime, key = info.key(text, reload.hash) }
        info_keys[path] = known
    end
    return info.suffix(shader_info[known.key])
end

-- Lists the shader files in shader_dir with mp.input.select and calls on_pick with the
-- chosen file's glsl-shaders entry; with none_label, a first item of that name calls
-- on_pick(false). current (a path) is preselected. The menu, when it was open, comes back
-- after the console closes. Returns false when there is nothing to pick from.
local function pick_shader(prompt, current, none_label, on_pick)
    if stale() then
        rebuild()
    end
    local names = r:list_shaders(o.shader_dir)
    if #names == 0 then
        say("no shaders in " .. o.shader_dir .. " (see shader_dir)")
        return false
    end
    local loaded = {}
    for _, sh in ipairs(state.shaders) do
        loaded[same_file_key(sh.source)] = true
    end
    local items, entries, default = {}, {}, nil
    if none_label then
        items[1], entries[1] = none_label, false
    end
    local want = current and same_file_key(current)
    for _, rel in ipairs(names) do
        local entry = shader_entry(rel)
        local key = same_file_key(entry)
        items[#items + 1] = rel .. (loaded[key] and "  (loaded)" or "") .. info_suffix(entry)
        entries[#entries + 1] = entry
        if key == want then
            default = #items
        end
    end
    local was_open = ui:is_open()
    close_menu()
    state.console = true
    input.select({
        prompt = prompt,
        items = items,
        default_item = default,
        submit = function(index)
            if entries[index] ~= nil then
                on_pick(entries[index])
            end
        end,
        closed = was_open and reopen or function()
            state.console = false
            publish_open()
        end,
    })
    return true
end

local function add_shader()
    pick_shader("Add shader:", nil, nil, function(entry)
        set_shaders(function(list)
            list[#list + 1] = entry
            return tostring(#list)
        end)
    end)
end

-- c: the selected row's shader is replaced in place, so the order of a chain stays. With no
-- shader loaded it adds one.
local function change_shader()
    local row = selected_row()
    local i = row and row.shader
    if not i or not state.shaders[i] then
        return add_shader()
    end
    local sh = state.shaders[i]
    pick_shader("Change " .. opts.shader_name(sh.source) .. " to:", sh.source, nil, function(entry)
        -- sh.path is current here: applying a pending value updates it with the new copy.
        local changed = set_shaders(function(list)
            local at = index_in_list(list, sh.path)
            if not at then
                return false
            end
            list[at] = entry
            return tostring(at)
        end)
        if not changed then
            say("the shader list changed; pick again")
        end
    end)
end

local function remove_shader()
    local row = selected_row()
    local i = row and row.shader
    local sh = i and state.shaders[i]
    if not sh then
        return
    end
    local removed = set_shaders(function(list)
        local at = index_in_list(list, sh.path)
        if not at then
            return false
        end
        table.remove(list, at)
        return list[at] and tostring(at) or (#list > 0 and tostring(#list) or nil)
    end)
    if removed then
        say("removed " .. opts.shader_name(sh.source))
    end
end

-- hookdial/pick, without the menu: the chosen shader replaces every loaded one, or the first
-- item turns them all off.
local function pick_alone()
    if state.console then
        return
    end
    if stale() then
        rebuild() -- the first shader is preselected, so the list must be current
    end
    local first = state.shaders[1]
    pick_shader("Use shader:", first and first.source, "(no shader)", function(entry)
        set_shaders(function(list)
            for k = #list, 1, -1 do
                list[k] = nil
            end
            list[1] = entry or nil
            return entry and "1" or nil
        end)
        say(entry and opts.shader_name(entry) or "no shader")
    end)
end

local actions = {
    move = function(a)
        local rows = state.m:rows()
        state.selected = model.next_selectable(rows, state.selected, a.delta)
        state.selected_id = rows[state.selected] and rows[state.selected].id
        refresh()
    end,
    adjust = function(a)
        local row = selected_row()
        if row and (row.kind == "param" or row.kind == "define") then
            handle(state.m:step(row.id, a.direction, a.size), row.shader, row.id)
            refresh()
        end
    end,
    reset = function()
        local row = selected_row()
        if row and row.kind ~= "message" then
            handle(state.m:reset(row.id), row.shader, row.kind ~= "shader" and row.id or nil)
            refresh()
        end
    end,
    reset_shader = function()
        local row = selected_row()
        if row and row.shader then
            handle(state.m:reset(tostring(row.shader)), row.shader, nil)
            refresh()
        end
    end,
    enter_value = enter_value,
    preset_save = preset_save,
    preset_load = preset_load,
    preset_delete = preset_delete,
    toggle_watch = function()
        set_watch(not r:is_watching())
    end,
    change_shader = change_shader,
    add_shader = add_shader,
    remove_shader = remove_shader,
    close = close_menu,
}

ui = ui_osd.new({
    mp = mp,
    options = { font_size = o.font_size, max_rows = o.max_rows },
    on_action = function(a)
        local fn = actions[a.type]
        if fn and state.m then
            fn(a)
        end
    end,
})

-- Observers ------------------------------------------------------------------------------------

-- Something needs the model kept current: the menu, hot reload or a script reading shaders.
local function tracking()
    return ui:is_open() or r:is_watching() or state.publishing
end

mp.observe_property("glsl-shaders", "native", function(_, list)
    r:prune() -- copies that left the list, also through outside changes
    if not state.m or r:caused(list) then
        return
    end
    -- The picker sets the list and rebuilds at once; nothing is left to read then.
    if tracking() and stale() then
        rebuild()
        refresh()
    end
end)

mp.observe_property("current-vo", "string", function(_, vo)
    if not state.m or not vo or vo == "" then
        return
    end
    local want = vo == "gpu" and "gpu" or "gpu-next"
    if want ~= state.m.config.vo then
        state.failed_text = {} -- the other renderer compiles afresh and reports its own errors
    end
    if want ~= state.m.config.vo and tracking() then
        rebuild()
        refresh()
    end
end)

mp.observe_property("glsl-shader-opts", "string", function()
    if not state.m or not (ui:is_open() or state.publishing) then
        return
    end
    local current = mp.get_property("glsl-shader-opts", "")
    if state.written and not opts.same(opts.parse_list(current), opts.parse_list(state.written)) then
        rebuild()
        refresh()
    end
end)

mp.register_event("shutdown", function()
    r:unwatch()
    r:cleanup()
end)

-- Bindings and messages ------------------------------------------------------------------------

mp.add_key_binding("Alt+h", "toggle", toggle_menu)
mp.add_key_binding(nil, "watch", function()
    set_watch(not r:is_watching())
end)
mp.add_key_binding(nil, "reload", reload_all)
mp.add_key_binding(nil, "pick", pick_alone)

mp.register_script_message("toggle", toggle_menu)
mp.register_script_message("open", function()
    if not ui:is_open() and not state.console then
        open_menu()
    end
end)
mp.register_script_message("close", close_menu)
mp.register_script_message("reload", reload_all)
mp.register_script_message("watch", function(arg)
    if arg == "on" then
        set_watch(true)
    elseif arg == "off" then
        set_watch(false)
    else
        set_watch(not r:is_watching())
    end
end)

-- The API for other scripts (docs/api.md). Commands read the shader files first when
-- glsl-shaders changed since the last load; invalid ones log a warning and change nothing.
local commands = {
    publish = function(cmd)
        state.publishing = cmd.state == "on"
        if state.publishing then
            rebuild()
            publish_shaders()
        else
            mp.del_property("user-data/hookdial/shaders")
        end
        return true
    end,
    set = function(cmd, i, id)
        local kind, name = id:match("^%d+/([pd])/(.+)$")
        local value = parse_input({ kind = kind == "p" and "param" or "define", shader = i, name = name }, cmd.value)
        if value == nil then
            return false, "not a valid value for " .. cmd.name .. ": " .. cmd.value
        end
        handle(state.m:set(id, value), i, id)
        return true
    end,
    step = function(cmd, i, id)
        handle(state.m:step(id, cmd.direction, cmd.size), i, id)
        return true
    end,
    reset = function(_, i, id)
        handle(state.m:reset(id or tostring(i)), i, id)
        return true
    end,
    ["preset-save"] = function(cmd, i)
        return save_preset(i, cmd.preset)
    end,
    ["preset-load"] = function(cmd, i)
        return load_preset(i, cmd.preset)
    end,
    ["preset-delete"] = function(cmd, i)
        return delete_preset(i, cmd.preset)
    end,
}

local function run_command(op, ...)
    local cmd, err = api.parse(op, { ... })
    if not cmd then
        mp.msg.warn(err)
        return
    end
    local i, id
    if cmd.shader then
        if stale() then
            rebuild()
        end
        i, err = api.find_shader(state.m, cmd.shader)
        if i and cmd.name then
            id, err = api.value_id(state.m, i, cmd.name)
        end
        if err then
            mp.msg.warn(op .. ": " .. err)
            return
        end
    end
    local ok, msg = commands[op](cmd, i, id)
    if not ok then
        mp.msg.warn(op .. ": " .. tostring(msg))
    elseif msg then
        mp.msg.info(op .. ": " .. msg)
    end
    refresh()
end

for op in pairs(commands) do
    mp.register_script_message(op, function(...)
        run_command(op, ...)
    end)
end

mp.set_property_native("user-data/hookdial/api_version", api.VERSION)
mp.set_property_native("user-data/hookdial/watching", false)
publish_open()

if o.watch then
    -- Wait for the options from the command line and mpv.conf to settle.
    mp.add_timeout(0, function()
        set_watch(true)
    end)
end
