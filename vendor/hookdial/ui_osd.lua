-- hookdial/ui_osd.lua — the built-in ASS overlay (docs/spec.md section 5.7, task 10).
--
-- Pure parts (no mp, io, os), tested headless by tests/unit/test_ui_osd.lua:
--   M.window(count, selected, max_rows, first) -> first, last
--   M.render(view, layout) -> ASS text
--   M.measure(s, size) -> estimated width in pixels at font size `size`
--   M.fit(s, max_w, size) -> s, or s shortened with an ellipsis to fit max_w pixels
-- The adapter M.new({ mp, options, on_action }) owns one ass-events overlay, the forced
-- key bindings and the resize handling. It never changes state; main owns the selection.

local M = {}

-- ASS colours are &HBBGGRR&; the palette is given in RGB here and converted once.
local function bgr(r, g, b)
    return string.format("%02X%02X%02X", b, g, r)
end

-- The same palette as Tessera Wall's windows and on-video messages (warm near-black, amber
-- accent), so the two read as one family wherever they meet.
local COLOR = {
    bg = bgr(20, 17, 21), -- panel background (#141115)
    bg_a = "27", -- ASS alpha: 00 is opaque, FF clear; 85 % opaque, as Tessera's message boxes
    sel = bgr(49, 41, 51), -- selected row highlight
    sel_a = "00",
    rule = bgr(104, 94, 106), -- thin line under shader rows
    rule_a = "40",
    track = bgr(124, 111, 125), -- slider track
    track_a = "40",
    text = bgr(232, 229, 232),
    bright = bgr(255, 255, 255),
    dim = bgr(177, 169, 178),
    accent = bgr(255, 181, 71), -- slider fill and changed values
    warning = bgr(255, 138, 128), -- status and message rows
}

-- \, {, } and newlines must not reach libass as control characters. ASS has no escape for a
-- backslash, so like mpv's escape-ass a WORD JOINER (U+2060) follows it: "C:\new" then can't
-- read as a line break. One pass, so an already-escaped sequence is not escaped twice.
local ESCAPE = {
    ["\\"] = "\\\226\129\160",
    ["{"] = "\\{",
    ["}"] = "\\}",
    ["\n"] = "\\N",
}

local function esc(s)
    return (tostring(s):gsub("[\\{}\n]", ESCAPE))
end

-- Text width by estimate: libass gives a script no font metrics, so each character gets a
-- rough advance in ems for a proportional sans-serif (mpv's default OSD font). Wide letters
-- and capitals count more, narrow ones less; the estimate errs wide so text rarely reaches
-- the \clip, which stays as a backstop.
local UTF8_CHAR = "[%z\1-\127\194-\244][\128-\191]*"
local ELLIPSIS = "\226\128\166" -- U+2026
local ELLIPSIS_EM = 0.9

local function em_width(ch)
    if #ch > 1 then
        return 0.65
    elseif ch:find("[mwMW@%%]") then
        return 0.88
    elseif ch:find("[iljtfrI1!|.,:;' ()%[%]]") then
        return 0.34
    elseif ch:find("[%u%d_]") then
        return 0.66
    end
    return 0.56
end

function M.measure(s, size)
    local em = 0
    for ch in tostring(s or ""):gmatch(UTF8_CHAR) do
        em = em + em_width(ch)
    end
    return em * size
end

-- s unchanged when it fits max_w; otherwise the longest prefix that fits with a trailing
-- ellipsis (never splitting a UTF-8 sequence), or "" when not even the ellipsis fits.
function M.fit(s, max_w, size)
    s = tostring(s or "")
    if M.measure(s, size) <= max_w then
        return s
    end
    local budget = max_w / size - ELLIPSIS_EM
    if budget < 0 then
        return ""
    end
    local used, cut = 0, 0
    for pos, ch in s:gmatch("()(" .. UTF8_CHAR .. ")") do
        used = used + em_width(ch)
        if used > budget then
            break
        end
        cut = pos + #ch - 1
    end
    return (s:sub(1, cut):gsub("%s+$", "")) .. ELLIPSIS
end

-- Visible row range. Keeps the previous first (nil on open) while the selection is inside
-- first .. first + max_rows - 1; otherwise scrolls by the smallest amount. first is always
-- clamped so the window never runs past the end. With no rows: 1, 0.
function M.window(count, selected, max_rows, first)
    if count <= 0 then
        return 1, 0
    end
    max_rows = math.max(1, max_rows or count)
    selected = math.max(1, math.min(count, selected or 1))
    local max_first = math.max(1, count - max_rows + 1)
    if not first then
        -- On open the selection sits as close to the top as the list allows.
        first = math.min(selected, max_first)
    else
        first = math.max(1, math.min(max_first, first))
        if selected < first then
            first = selected
        elseif selected > first + max_rows - 1 then
            first = selected - max_rows + 1
        end
    end
    return first, math.min(count, first + max_rows - 1)
end

function M.render(view, layout)
    view = view or {}
    layout = layout or {}
    local rows = view.rows or {}
    local width = layout.width or 1280
    local height = layout.height or 720
    local fs = layout.font_size or 22
    local max_rows = layout.max_rows or 18

    local first, last = M.window(#rows, view.selected, max_rows, layout.first)
    local nvis = math.max(0, last - first + 1)

    local pad = math.floor(fs * 0.7)
    local row_h = math.floor(fs * 1.5)
    local title_h = math.floor(fs * 1.7)
    local small_fs = math.floor(fs * 0.72)
    local line_h = math.floor(small_fs * 1.35)

    local panel_w = math.min(width, math.max(240, math.floor(width * 0.36)))
    local title_y = pad
    local rows_y = title_y + title_h
    local sel_row = rows[view.selected or 0]
    local help = sel_row and sel_row.desc and sel_row.kind ~= "shader" and sel_row.desc or nil
    -- An empty list still takes one row, for the "no shaders loaded" line.
    local foot_y = rows_y + math.max(nvis, 1) * row_h + math.floor(fs * 0.25)
    local foot_h = line_h * (3 + ((view.footer or "") ~= "" and 1 or 0) + (help and 1 or 0))
    local panel_h = math.min(height, foot_y + foot_h + math.floor(pad * 0.6))

    local value_w = math.floor(panel_w * 0.2)
    local value_x = panel_w - pad
    local bar_x0 = pad + math.floor(panel_w * 0.44)
    local bar_w = math.max(10, value_x - value_w - bar_x0)
    local bar_h = math.max(4, math.floor(fs * 0.32))

    local out = {}

    local function tag(s)
        return "{" .. s .. "}"
    end

    -- A filled rectangle; drawing coordinates are PlayRes pixels (\p1, no font scaling).
    local function rect(x, y, w, h, col, alpha)
        if w <= 0 or h <= 0 then
            return
        end
        out[#out + 1] = tag(
            string.format("\\an7\\pos(%d,%d)\\q2\\p1\\bord0\\shad0\\1c&H%s&\\1a&H%s&", x, y, col, alpha)
        ) .. string.format("m 0 0 l %d 0 %d %d 0 %d{\\p0}", w, w, h, h)
    end

    -- Text is clipped to the panel (or to clip_w) so long messages never spill over the video.
    local function clip(w)
        return string.format("\\clip(0,0,%d,%d)", w or (panel_w - math.floor(pad / 2)), height)
    end

    -- Width available to a line of text that starts at pad and is clipped by clip().
    local text_w = panel_w - pad - math.floor(pad / 2)

    -- Bold text is measured about 6% wider. keep = true skips the ellipsis (fixed text whose
    -- real width is known to fit; the estimate errs wide), leaving only the clip.
    local function text(x, y, size, col, bold, s, keep)
        out[#out + 1] = tag(
            string.format("\\an7\\pos(%d,%d)\\q2\\fs%d\\b%d\\1c&H%s&", x, y, size, bold and 1 or 0, col) .. clip()
        ) .. esc(keep and s or M.fit(s, text_w, bold and size * 1.06 or size))
    end

    -- Panel and title.
    rect(0, 0, panel_w, panel_h, COLOR.bg, COLOR.bg_a)
    text(pad, title_y, fs, COLOR.bright, true, view.title or "hookdial")

    for i = first, last do
        local row = rows[i] or {}
        local k = i - first
        local y = rows_y + k * row_h + math.floor((row_h - fs) * 0.5)
        local selected = i == view.selected

        if selected then
            rect(2, rows_y + k * row_h, panel_w - 4, row_h, COLOR.sel, COLOR.sel_a)
        end

        local warned = row.status ~= nil or row.message ~= nil

        if row.kind == "message" then
            text(pad, y, fs, COLOR.warning, false, row.message or row.label or "")
        elseif row.kind == "shader" then
            local col = warned and COLOR.warning or COLOR.bright
            local line = tag(string.format("\\an7\\pos(%d,%d)\\q2\\fs%d\\b1\\1c&H%s&", pad, y, fs, col) .. clip())
                .. esc(M.fit(row.label or "", text_w, fs * 1.06))
            local nxt = rows[i + 1]
            local repeated = nxt and nxt.kind == "message" and nxt.shader == row.shader
            if row.message and not repeated then
                -- The inline message gets what is left of the line after the label.
                local left = text_w - M.measure(M.fit(row.label or "", text_w, fs * 1.06), fs * 1.06)
                local msg = M.fit(row.message, left - M.measure("  ", small_fs), small_fs)
                if msg ~= "" then
                    line = line .. tag(string.format("\\fs%d\\b0\\1c&H%s&", small_fs, COLOR.dim)) .. "  " .. esc(msg)
                end
            end
            out[#out + 1] = line
            rect(pad, rows_y + k * row_h + row_h - 2, panel_w - 2 * pad, 1, COLOR.rule, COLOR.rule_a)
        else
            -- param and define rows: label (+ desc), bar for fraction, value on the right.
            local label_col = warned and COLOR.warning or (selected and COLOR.bright or COLOR.text)
            -- The label stops before the bar (or the value when there is no bar); the
            -- description is shown for the selected row under the list.
            local label_end = (row.fraction ~= nil and bar_x0 or value_x - value_w) - math.floor(pad / 2)
            out[#out + 1] = tag(
                string.format("\\an7\\pos(%d,%d)\\q2\\fs%d\\b0\\1c&H%s&", pad, y, fs, label_col) .. clip(label_end)
            ) .. esc(
                M.fit((selected and "» " or "") .. (row.label or row.name or ""), label_end - pad, fs)
            )

            local value_col = warned and COLOR.warning
                or (row.pending and COLOR.dim or (row.changed and COLOR.accent or COLOR.bright))
            -- The fill is the accent whatever the value, as Tessera's sliders; the number says
            -- whether it was changed.
            local fill_col = warned and COLOR.warning or (row.pending and COLOR.dim or COLOR.accent)
            if row.fraction ~= nil then
                local frac = math.max(0, math.min(1, row.fraction))
                local bar_y = rows_y + k * row_h + math.floor((row_h - bar_h) / 2)
                rect(bar_x0, bar_y, bar_w, bar_h, COLOR.track, COLOR.track_a)
                rect(bar_x0, bar_y, math.floor(bar_w * frac + 0.5), bar_h, fill_col, "00")
            end
            if row.value_text ~= nil then
                out[#out + 1] = tag(
                    string.format("\\an9\\pos(%d,%d)\\q2\\fs%d\\b0\\1c&H%s&", value_x, y, fs, value_col)
                ) .. esc(row.value_text)
            end
        end
    end

    if nvis == 0 then
        text(pad, rows_y + math.floor((row_h - fs) * 0.5), fs, COLOR.dim, false, "no shaders loaded")
    end

    -- Footer: the selected row's description, key hints, then the view's own footer note.
    local fy = foot_y
    if help then
        text(pad, fy, small_fs, COLOR.text, false, help)
        fy = fy + line_h
    end
    -- Short lines, so the hints fit the narrowest panel.
    text(pad, fy, small_fs, COLOR.dim, false, "Up/Down move  Left/Right adjust (Shift, Ctrl)", true)
    text(pad, fy + line_h, small_fs, COLOR.dim, false, "Enter value  r reset  s/l/d presets  Esc close", true)
    text(pad, fy + 2 * line_h, small_fs, COLOR.dim, false, "c change shader  a add  x remove  w hot reload", true)
    if (view.footer or "") ~= "" then
        text(pad, fy + 3 * line_h, small_fs, COLOR.text, false, view.footer)
    end

    return table.concat(out, "\n")
end

-- Adapter ------------------------------------------------------------------------------------

-- Key bindings while the overlay is open: { key, name, action, repeatable }.
-- Only the arrow keys, PgUp and PgDn repeat when held (docs/spec.md section 5.7).
local function bindings(self)
    local send = function(action)
        return function()
            self.on_action(action)
        end
    end
    return {
        { "Up", "hookdial-up", send({ type = "move", delta = -1 }), true },
        { "Down", "hookdial-down", send({ type = "move", delta = 1 }), true },
        { "PGUP", "hookdial-page-up", send({ type = "move", delta = -self.max_rows }), true },
        { "PGDWN", "hookdial-page-down", send({ type = "move", delta = self.max_rows }), true },
        { "Home", "hookdial-home", send({ type = "move", delta = -math.huge }), false },
        { "End", "hookdial-end", send({ type = "move", delta = math.huge }), false },
        { "Left", "hookdial-left", send({ type = "adjust", direction = -1, size = "normal" }), true },
        { "Right", "hookdial-right", send({ type = "adjust", direction = 1, size = "normal" }), true },
        { "Shift+Left", "hookdial-coarse-left", send({ type = "adjust", direction = -1, size = "coarse" }), true },
        { "Shift+Right", "hookdial-coarse-right", send({ type = "adjust", direction = 1, size = "coarse" }), true },
        { "Ctrl+Left", "hookdial-fine-left", send({ type = "adjust", direction = -1, size = "fine" }), true },
        { "Ctrl+Right", "hookdial-fine-right", send({ type = "adjust", direction = 1, size = "fine" }), true },
        { "r", "hookdial-reset", send({ type = "reset" }), false },
        { "R", "hookdial-reset-shader", send({ type = "reset_shader" }), false },
        { "Enter", "hookdial-enter-value", send({ type = "enter_value" }), false },
        { "s", "hookdial-preset-save", send({ type = "preset_save" }), false },
        { "l", "hookdial-preset-load", send({ type = "preset_load" }), false },
        { "d", "hookdial-preset-delete", send({ type = "preset_delete" }), false },
        { "w", "hookdial-toggle-watch", send({ type = "toggle_watch" }), false },
        { "c", "hookdial-change-shader", send({ type = "change_shader" }), false },
        { "a", "hookdial-add-shader", send({ type = "add_shader" }), false },
        { "x", "hookdial-remove-shader", send({ type = "remove_shader" }), false },
        { "ESC", "hookdial-close", send({ type = "close" }), false },
    }
end

function M.new(config)
    config = config or {}
    local mp = assert(config.mp, "ui_osd.new needs an mp table")
    local options = config.options or {}

    local self = {
        mp = mp,
        on_action = config.on_action or function() end,
        font_size = options.font_size or 22,
        max_rows = math.max(1, options.max_rows or 18),
        opened = false,
        overlay = nil,
        view = nil,
        first = nil,
        dimensions = nil,
        bound = nil,
        observer = nil,
    }
    return setmetatable(self, { __index = M })
end

function M:is_open()
    return self.opened
end

function M:open(view)
    if self.opened then
        -- Already open (main reopens after the console): keep the overlay and bindings.
        self.first = nil
        self:update(view)
        return
    end
    self.overlay = self.mp.create_osd_overlay("ass-events")
    self.opened = true
    self.first = nil

    self.bound = bindings(self)
    for _, b in ipairs(self.bound) do
        self.mp.add_forced_key_binding(b[1], b[2], b[3], { repeatable = b[4] })
    end

    self.observer = function(_, value)
        if
            self.opened
            and value
            and value.w
            and value.h
            and (not self.dimensions or value.w ~= self.dimensions.w or value.h ~= self.dimensions.h)
        then
            self:update(self.view)
        end
    end
    self.mp.observe_property("osd-dimensions", "native", self.observer)

    self:update(view)
end

function M:update(view)
    if not self.opened then
        return
    end
    if view then
        self.view = view
    end
    view = self.view
    if not view then
        return
    end

    local dims = self.mp.get_property_native("osd-dimensions")
    if not dims or not dims.w or not dims.h or dims.w <= 0 or dims.h <= 0 then
        dims = { w = 1280, h = 720 } -- vo=null, or before the window maps
    end
    self.dimensions = dims
    -- font_size is "at 720p": lay out in a 720-line space that libass scales to the window.
    local res_y = 720
    local res_x = math.floor(res_y * dims.w / dims.h + 0.5)

    local count = view.rows and #view.rows or 0
    self.first = M.window(count, view.selected, self.max_rows, self.first)

    local overlay = self.overlay
    overlay.res_x = res_x
    overlay.res_y = res_y
    overlay.data = M.render(view, {
        width = res_x,
        height = res_y,
        font_size = self.font_size,
        max_rows = self.max_rows,
        first = self.first,
    })
    overlay:update()
end

function M:close()
    if not self.opened then
        return
    end
    self.opened = false
    for _, b in ipairs(self.bound or {}) do
        self.mp.remove_key_binding(b[2])
    end
    self.bound = nil
    if self.observer then
        self.mp.unobserve_property(self.observer)
        self.observer = nil
    end
    if self.overlay then
        self.overlay:remove()
        self.overlay = nil
    end
    self.view = nil
    self.first = nil
    self.dimensions = nil
end

return M
