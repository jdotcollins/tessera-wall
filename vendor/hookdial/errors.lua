-- hookdial/errors.lua -- pure: turn mpv log messages into shader error events.
-- See docs/spec.md section 5.5. Takes strings and tables, returns events; never touches
-- mp, mp.utils, io or os, and keeps no globals.

local M = {}

local DUMP_LINE = "^%[%s*(%d+)%]%s?(.*)$"

local BACKTRACE_FRAME = "^#%d+%s+0x[%x]+"

local NOISE = {
    ["Backtrace:"] = true,
    ["shaderc output:"] = true,
    ["Failed creating render pass for dispatch"] = true,
    ["Failed executing hook, disabling"] = true,
}

local SECTIONS = {
    ["GLSL source:"] = true,
    ["vertex shader source:"] = true,
    ["fragment shader source:"] = true,
    ["compute shader source:"] = true,
}

-- The one-line parse errors of gpu/user_shaders.c (docs/spec.md section 5.5).
local GPU_PARSE_PATTERNS = {
    "^Unrecognized PARAM TYPE: '.-'!$",
    "^Missing type for param '.-'$",
    "^Unrecognized command '.-'!$",
    "^Error while parsing .+!$", -- PARAM, OFFSET, WIDTH, HEIGHT, WHEN, COMPONENTS, COMPUTE, SIZE
    "^Error while parsing TEXTURE body: ",
    "^ENUM parameter '.+",
    "^Missing initial parameter value!$",
    "^Expected PARAM header!$",
    "^Shader defines too many parameters!$",
    "^Value of .+ for option '(.-)' out of range %[.+",
    "^Invalid value for option '(.-)': '.-'$",
    "^Passes may only hook up to %d+ textures!$",
    "^Passes may only bind up to %d+ textures!$",
    "^Invalid COMPONENTS: %-?%d+$",
    "^Unrecognized/unavailable FORMAT name: '.-'!$",
    "^Unrecognized FILTER: '.-'!$",
    "^Unrecognized BORDER: '.-'!$",
    "^No FORMAT specified%.$",
    "^The specified texture format cannot be filtered!$",
    "^Shader TEXTURE size mismatch: got %d+ bytes, expected %d+!$",
}

-- The formats that name a param; other quoted strings (a TYPE, a command) are not params.
local PARAM_NAME_PATTERNS = {
    "^Missing type for param '(.-)'",
    "^ENUM parameter '(.-)'",
    "^Value of .+ for option '(.-)' out of range",
    "^Invalid value for option '(.-)':",
}

local function trim(s)
    s = s:gsub("^%s+", "")
    s = s:gsub("%s+$", "")
    return s
end

local function rstrip(s)
    return (s:gsub("%s+$", ""))
end

-- Split into lines at \n; a trailing \r (CRLF files) goes with the line's newline.
local function split_lines(text)
    local lines = {}
    local pos = 1
    while pos <= #text do
        local nl = string.find(text, "\n", pos, true)
        local line
        if nl then
            line = string.sub(text, pos, nl - 1)
            pos = nl + 1
        else
            line = string.sub(text, pos)
            pos = #text + 1
        end
        lines[#lines + 1] = line:gsub("\r$", "")
    end
    return lines
end

-- Remove the empty token shaderc prints before some messages, collapse runs of spaces.
local function clean_compile_message(msg)
    msg = msg:gsub("^%s*''%s*:%s*", "")
    msg = msg:gsub("%s+", " ")
    return trim(msg)
end

-- The line that starts a compile error: shaderc's "input:N: error: <msg>", or an OpenGL
-- driver's "0:N(c): error" / "0(N) : error", best effort (untested, section 5.5).
local function compile_start(line)
    local n, msg = line:match("^input:(%d+): error:%s?(.*)$")
    if n then
        return tonumber(n), msg
    end
    n, msg = line:match("^0:(%d+)%(%d+%)%s*:%s*error:?%s?(.*)$")
    if n then
        return tonumber(n), msg
    end
    n, msg = line:match("^0%((%d+)%)%s*:%s*error:?%s?(.*)$")
    if n then
        return tonumber(n), msg
    end
    return nil
end

local function new_compile(vo, n, message)
    return {
        kind = "compile",
        vo = vo,
        line = n,
        message = clean_compile_message(message),
        sections = {},
        cur = nil,
    }
end

local function new_parse(message)
    return { kind = "parse", message = message, open = false, dump = {} }
end

-- The dump section that names the user's code: on gpu-next the compute pass when there is
-- one, else the fragment shader; on vo=gpu the GLSL source. Otherwise whatever was dumped.
local function pick_section(vo, sections)
    local preferred = {}
    if vo == "gpu-next" then
        preferred[#preferred + 1] = "compute shader source:"
        preferred[#preferred + 1] = "fragment shader source:"
    end
    preferred[#preferred + 1] = "GLSL source:"
    for _, want in ipairs(preferred) do
        for _, s in ipairs(sections) do
            if s.name == want then
                return s
            end
        end
    end
    return sections[#sections]
end

local function section_map(section)
    local map = {}
    for _, d in ipairs(section.lines) do
        map[d.n] = rstrip(d.text)
    end
    return map
end

-- Line n of the compile dump is a line of the user's GLSL, which several loaded shaders can
-- contain (hook bodies look alike). Each candidate line is scored by the run of consecutive
-- dump lines through n that also line up with consecutive lines of the shader's text. A run
-- counts when it has at least three lines, or when it is a whole body (the shader's lines
-- just outside it are //! directives or the ends of the file), so a short hook still maps
-- but a line shared by two shaders (a return, a brace) does not. The longest run wins; ties
-- go to the first shader and its first line.
local function find_compile_match(self, section, n)
    local dump = section_map(section)
    local want = dump[n]
    if not want then
        return nil
    end
    local best_sh, best_line, best_run = nil, nil, 0
    for _, sh in ipairs(self.shaders) do
        if type(sh.text) == "string" then
            local stripped = {}
            for i, l in ipairs(split_lines(sh.text)) do
                stripped[i] = rstrip(l)
            end
            for i, s in ipairs(stripped) do
                if s == want then
                    local lo, hi = i, i
                    while stripped[lo - 1] and dump[n - (i - lo) - 1] and stripped[lo - 1] == dump[n - (i - lo) - 1] do
                        lo = lo - 1
                    end
                    while stripped[hi + 1] and dump[n + (hi - i) + 1] and stripped[hi + 1] == dump[n + (hi - i) + 1] do
                        hi = hi + 1
                    end
                    local run = hi - lo + 1
                    local function edge(l)
                        return l == nil or l:sub(1, 3) == "//!"
                    end
                    if (run >= 3 or (edge(stripped[lo - 1]) and edge(stripped[hi + 1]))) and run > best_run then
                        best_sh, best_line, best_run = sh, i, run
                    end
                end
            end
        end
    end
    return best_sh, best_line
end

-- The gpu-next parse dump is the user's file: every dumped line must sit in the shader's
-- text at its printed number.
local function dump_matches_shader(text, dump)
    if type(text) ~= "string" or #dump == 0 then
        return false
    end
    local lines = split_lines(text)
    for _, d in ipairs(dump) do
        local l = lines[d.n]
        if l == nil or rstrip(l) ~= rstrip(d.text) then
            return false
        end
    end
    return true
end

local function declares_param(sh, name)
    local parse = sh.parse or {}
    for _, p in ipairs(parse.params or {}) do
        if p.name == name then
            return true
        end
    end
    return false
end

-- A shader vo=gpu refuses to parse: hookdial's parser found errors, or it has params only
-- gpu-next accepts. (A shader that only calls a gpu-next builtin parses; it fails to compile.)
local function has_problem(sh)
    local parse = sh.parse or {}
    return (parse.errors and #parse.errors > 0) or (parse.gpu_next_reason == "params")
end

-- On vo=gpu, an error from a shader already known to need gpu-next tells the user nothing
-- new: the menu says "needs vo=gpu-next". Such events are marked expected.
local function gpu_next_only(sh)
    local parse = sh.parse or {}
    return parse.requires_gpu_next == true and not (parse.errors and #parse.errors > 0)
end

-- The same (shader, line, message) within 2 seconds of clock() is reported once: with
-- --log-file, vo=gpu printed each parse error twice.
local function emit(self, event, events)
    local key = tostring(event.shader or "")
        .. "\1"
        .. tostring(event.line or "")
        .. "\1"
        .. tostring(event.message or "")
    local now = self.clock()
    for k, t in pairs(self.seen) do
        if now - t >= 2 then
            self.seen[k] = nil
        end
    end
    local last = self.seen[key]
    if last ~= nil and now - last < 2 then
        return
    end
    self.seen[key] = now
    events[#events + 1] = event
end

local function emit_compile(self, p, events)
    local event = { kind = "compile", shader = nil, source = nil, line = nil, message = p.message }
    local section = pick_section(p.vo, p.sections)
    if section and p.line ~= nil then
        local sh, uline = find_compile_match(self, section, p.line)
        if sh then
            event.shader = sh.name
            event.source = sh.source
            event.line = uline
            event.expected = p.vo == "gpu" and gpu_next_only(sh) or nil
        end
    end
    emit(self, event, events)
end

local function emit_parse(self, p, events)
    local event = { kind = "parse", shader = nil, source = nil, line = nil, message = p.message }
    for _, sh in ipairs(self.shaders) do
        if dump_matches_shader(sh.text, p.dump) then
            event.shader = sh.name
            event.source = sh.source
            break
        end
    end
    emit(self, event, events)
end

-- A vo=gpu parse error is complete in one line. It names its shader when the message quotes
-- a param that exactly one loaded shader declares; else when exactly one loaded shader has
-- parse errors or needs gpu-next.
local function emit_gpu_parse(self, message, events)
    local event = { kind = "parse", shader = nil, source = nil, line = nil, message = message }
    local found, count = nil, 0
    local param
    for _, pattern in ipairs(PARAM_NAME_PATTERNS) do
        param = param or message:match(pattern)
    end
    if param then
        for _, sh in ipairs(self.shaders) do
            if declares_param(sh, param) then
                count = count + 1
                found = sh
            end
        end
    end
    if count ~= 1 then
        found, count = nil, 0
        for _, sh in ipairs(self.shaders) do
            if has_problem(sh) then
                count = count + 1
                found = sh
            end
        end
    end
    if count == 1 then
        event.shader = found.name
        event.source = found.source
        event.expected = gpu_next_only(found) or nil
    elseif count > 1 then
        -- Not attributable, but explained when every candidate needs gpu-next anyway.
        local all = true
        for _, sh in ipairs(self.shaders) do
            if has_problem(sh) and not gpu_next_only(sh) then
                all = false
            end
        end
        event.expected = all or nil
    end
    emit(self, event, events)
end

local function handle_line(self, prefix, line, events)
    if prefix:sub(1, 3) ~= "vo/" then
        return
    end

    local p = self.pending

    -- A dump line belongs to the open dump.
    local n, text = line:match(DUMP_LINE)
    if n then
        if not p and self.recent then
            self.recent.cur.lines[#self.recent.cur.lines + 1] = { n = tonumber(n), text = text }
        elseif p then
            n = tonumber(n)
            if p.kind == "compile" then
                if not p.cur then
                    p.cur = { name = "", lines = {} }
                    p.sections[#p.sections + 1] = p.cur
                end
                p.cur.lines[#p.cur.lines + 1] = { n = n, text = text }
            elseif p.kind == "parse" and p.open then
                p.dump[#p.dump + 1] = { n = n, text = text }
            end
        end
        return
    end

    local trimmed = trim(line)
    local structure = SECTIONS[trimmed]
        or trimmed:match("^shaderc compile status") ~= nil
        or trimmed:match("^%a+ shader compile log %(status=%-?%d+%):$") ~= nil
    local is_libplacebo = prefix == "vo/gpu-next/libplacebo"
    local is_gpu_backend = prefix:sub(1, 7) == "vo/gpu/"
    local en, emsg
    if is_libplacebo or is_gpu_backend then
        en, emsg = compile_start(line)
    end

    -- A line that is not a dump line ends the dump that completes a pending event; the
    -- compile dump's own section headers belong to it instead. A compile error whose dump came
    -- first (Mesa's OpenGL) stays open through the further errors of its compile log.
    if p and not structure then
        if p.kind == "compile" and p.cur and not (p.dumped_first and en) then
            emit_compile(self, p, events)
            self.pending = nil
        elseif p.kind == "parse" and p.open then
            emit_parse(self, p, events)
            self.pending = nil
        end
        p = self.pending
    end

    -- vo=gpu on Mesa's OpenGL prints a failed shader's source before its compile log: the dump
    -- is kept until the error after it, and anything else in between means it was not one.
    if not structure and not en then
        self.recent = nil
    end

    if trimmed == "" or NOISE[trimmed] or trimmed:match(BACKTRACE_FRAME) then
        return
    end

    if structure then
        if SECTIONS[trimmed] and p and p.kind == "compile" then
            p.cur = { name = trimmed, lines = {} }
            p.sections[#p.sections + 1] = p.cur
        elseif SECTIONS[trimmed] and not p and is_gpu_backend then
            self.recent = self.recent or { sections = {} }
            self.recent.cur = { name = trimmed, lines = {} }
            self.recent.sections[#self.recent.sections + 1] = self.recent.cur
        end
        return
    end

    if en then
        -- Keep the first error of a burst (usually the cause) until its dump arrives.
        if not (p and p.kind == "compile" and (not p.cur or p.dumped_first)) then
            local c = new_compile(is_libplacebo and "gpu-next" or "gpu", en, emsg)
            if self.recent and is_gpu_backend then
                c.sections, c.cur, c.dumped_first = self.recent.sections, self.recent.cur, true
                self.recent = nil
            end
            self.pending = c
        end
        return
    end

    if is_libplacebo and trimmed == "Failed to parse user shader:" then
        if p and p.kind == "parse" and not p.open then
            p.open = true
            p.dump = {}
        end
        return
    end

    if prefix == "vo/gpu" then
        for _, pattern in ipairs(GPU_PARSE_PATTERNS) do
            if line:match(pattern) then
                emit_gpu_parse(self, line, events)
                return
            end
        end
        return
    end

    -- Any other libplacebo line is a candidate message for a gpu-next parse error; the
    -- first candidate since the last event is kept.
    if is_libplacebo then
        if not p then
            self.pending = new_parse(line)
        elseif p.kind == "parse" and not p.message then
            p.message = line
        end
    end
end

-- Public interface ---------------------------------------------------------------------------

-- shaders: { { name, source, text, parse } } currently loaded; clock: seconds, nil for one
-- that always returns 0.
function M.new(shaders, clock)
    local c = {
        shaders = {},
        clock = clock,
        seen = {},
        pending = nil,
        recent = nil, -- a source dump that came before its error (vo=gpu on Mesa)
    }
    if type(c.clock) ~= "function" then
        c.clock = function()
            return 0
        end
    end
    M.set_shaders(c, shaders)
    return setmetatable(c, { __index = M })
end

function M.set_shaders(self, shaders)
    self.shaders = {}
    if type(shaders) == "table" then
        for _, sh in ipairs(shaders) do
            if type(sh) == "table" then
                self.shaders[#self.shaders + 1] = sh
            end
        end
    end
end

-- msg = { prefix, level, text } exactly as mpv's log-message event. Returns the events this
-- message completed.
function M.feed(self, msg)
    local events = {}
    if type(msg) ~= "table" or type(msg.text) ~= "string" then
        return events
    end
    if msg.level ~= "error" and msg.level ~= "fatal" then
        return events
    end
    local prefix = type(msg.prefix) == "string" and msg.prefix or ""
    for _, line in ipairs(split_lines(msg.text)) do
        handle_line(self, prefix, line, events)
    end
    return events
end

-- Close any open dump; main calls this 100 ms after the last message.
function M.flush(self)
    local events = {}
    self.recent = nil -- a dump still waiting for its error belongs to no later error
    local p = self.pending
    if p then
        self.pending = nil
        if p.kind == "compile" then
            emit_compile(self, p, events)
        elseif p.kind == "parse" and p.open then
            -- A candidate whose "Failed to parse user shader:" never came is not a shader error.
            emit_parse(self, p, events)
        end
    end
    return events
end

function M.format(event)
    if type(event) ~= "table" then
        return "unknown shader: "
    end
    local shader = event.shader or "unknown shader"
    local message = event.message or ""
    if event.line then
        return string.format("%s: line %d: %s", shader, event.line, message)
    end
    return shader .. ": " .. message
end

return M
