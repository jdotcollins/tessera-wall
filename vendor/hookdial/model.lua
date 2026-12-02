-- The menu's state: loaded shaders, their values, stepping rules and the rows the UI shows.
-- Pure: no mp, io or os. See docs/spec.md section 5.3.

local params = require("params")
local opts = require("opts")

local M = {}
M.__index = M

local function log10(x)
    return math.log(x) / math.log(10)
end

local function round_to(v, decimals)
    local f = 10 ^ decimals
    return math.floor(v * f + 0.5) / f
end

-- A value record wraps a Param or Define with what stepping needs.
local function make_value(kind, rec)
    local v = { kind = kind, rec = rec, name = rec.name }
    v.is_enum = rec.enum ~= nil
    if kind == "param" then
        v.is_int = rec.type ~= "float"
        v.recompile = rec.qualifier == "constant" or rec.type == "define"
    else
        v.is_int = rec.is_int
        v.recompile = true
    end
    local min, max = rec.min, rec.max
    if v.is_enum then
        v.normal, v.fine, v.coarse, v.decimals = 1, 1, 1, 0
    elseif v.is_int then
        v.normal, v.fine = 1, 1
        v.coarse = (min and max) and math.max(1, math.floor((max - min) / 10 + 0.5)) or 10
        v.decimals = 0
    else
        local normal
        if min and max and max > min then
            normal = (max - min) / 100
        else
            local d = math.abs(rec.default or 0)
            normal = d > 0 and 10 ^ (math.floor(log10(d) + 1e-9) - 1) or 0.01
        end
        v.normal, v.fine, v.coarse = normal, normal / 10, normal * 10
        -- When fine is between 1 and 10 the negation gives -0, which LuaJIT's math.max keeps
        -- and tostring prints as "-0"; compare instead so decimals is always a plain integer.
        local d = -math.floor(log10(v.fine) + 1e-9)
        v.decimals = d > 6 and 6 or (d > 0 and d or 0)
    end
    v.lo = min
    if min and rec.min_exclusive then
        v.lo = min + v.fine
    end
    v.hi = max
    if max and rec.max_exclusive then
        v.hi = max - v.fine
    end
    return v
end

local function clamp(v, x)
    if v.is_int or v.is_enum then
        x = math.floor(x + 0.5)
    else
        x = round_to(x, v.decimals)
    end
    if v.lo and x < v.lo then
        x = v.lo
    end
    if v.hi and x > v.hi then
        x = v.hi
    end
    return x
end

-- Converts a typed value (number, or enum name) to the internal number; nil if invalid.
local function to_internal(v, value)
    if v.is_enum then
        if type(value) == "string" then
            for i, n in ipairs(v.rec.enum) do
                if n == value then
                    return i - 1
                end
            end
            value = tonumber(value) -- mpv also takes an ENUM by index
            if not value then
                return nil
            end
        end
        if type(value) == "number" and value == math.floor(value) and value >= 0 and value <= #v.rec.enum - 1 then
            return math.floor(value)
        end
        return nil
    end
    if type(value) == "string" then
        value = tonumber(value)
    end
    if type(value) ~= "number" or value ~= value then
        return nil
    end
    return value
end

local function to_external(v, x)
    if v.is_enum then
        return v.rec.enum[x + 1]
    end
    return x
end

local function in_bounds(v, x)
    return not ((v.rec.min and x < v.rec.min) or (v.rec.max and x > v.rec.max))
end

function M.new(config)
    local self = setmetatable({}, M)
    self.config = { defines = config and config.defines or "auto", vo = config and config.vo or "gpu-next" }
    self.shaders, self.baseline = {}, {}
    return self
end

function M:_build(i, entry, old)
    local s = {
        path = entry.path,
        source = entry.source or entry.path,
        text = entry.text,
        name = opts.shader_name(entry.path),
        values = {},
        order = {},
        status = nil,
        message = nil,
        pending = {},
    }
    if s.text then
        s.parse = params.parse(s.text)
        for _, p in ipairs(s.parse.params) do
            local v = make_value("param", p)
            local default = p.default
            local from_user = opts.effective(self.baseline, s.name, p.name)
            if from_user ~= nil then
                local x = to_internal(v, from_user)
                if x ~= nil and in_bounds(v, x) then
                    default = x
                end
            end
            v.default, v.current = default, default
            s.values["p/" .. p.name] = v
            s.order[#s.order + 1] = "p/" .. p.name
        end
        for _, d in ipairs(s.parse.defines) do
            local v = make_value("define", d)
            v.default, v.current = d.default, d.default
            s.values["d/" .. d.name] = v
            s.order[#s.order + 1] = "d/" .. d.name
        end
        if old then
            for key, v in pairs(s.values) do
                local o = old.values[key]
                if o and o.is_enum == v.is_enum and o.is_int == v.is_int and o.kind == v.kind then
                    if v.is_enum then
                        local x = to_internal(v, to_external(o, o.current))
                        if x ~= nil then
                            v.current = x
                        end
                    else
                        v.current = clamp(v, o.current)
                    end
                end
            end
        end
    end
    self.shaders[i] = s
end

function M:load(shaders, baseline)
    self.baseline = baseline or {}
    self.shaders = {}
    for i, entry in ipairs(shaders) do
        self:_build(i, entry, nil)
    end
end

function M:reload_shader(i, text)
    local old = self.shaders[i]
    if not old then
        return
    end
    self:_build(i, { path = old.path, source = old.source, text = text }, old)
    self.shaders[i].status, self.shaders[i].message = old.status, old.message
end

-- Errors that make shader i fail on the current renderer.
function M:_errors(s)
    local out = {}
    if s.parse then
        for _, e in ipairs(s.parse.errors) do
            if not (e.kind == "trailing_text" and self.config.vo == "gpu") then
                out[#out + 1] = e
            end
        end
    end
    return out
end

function M:_visible(s)
    local show_defines = self.config.defines == "always" or (self.config.defines == "auto" and #s.parse.params == 0)
    local keys = {}
    for _, key in ipairs(s.order) do
        if s.values[key].kind == "param" or show_defines then
            keys[#keys + 1] = key
        end
    end
    return keys
end

local function value_row(i, s, key, v)
    local r = {
        id = i .. "/" .. key,
        kind = v.kind,
        shader = i,
        name = v.name,
        label = v.name,
        desc = v.rec.desc,
        changed = v.current ~= v.default,
        pending = s.pending[key] == true,
        selectable = true,
    }
    if v.is_enum then
        r.value_text = v.rec.enum[v.current + 1]
        local n = #v.rec.enum
        r.fraction = n > 1 and v.current / (n - 1) or nil
    else
        r.value_text = v.is_int and string.format("%d", v.current)
            or string.format("%." .. string.format("%d", v.decimals) .. "f", v.current)
        local min, max = v.rec.min, v.rec.max
        if min and max and max > min then
            r.fraction = (v.current - min) / (max - min)
        end
    end
    return r
end

function M:rows()
    local rows = {}
    local names = {}
    for i, s in ipairs(self.shaders) do
        names[s.name] = names[s.name] or {}
        table.insert(names[s.name], i)
    end
    for i, s in ipairs(self.shaders) do
        local head = { id = tostring(i), kind = "shader", shader = i, label = s.name, selectable = true }
        rows[#rows + 1] = head
        local msgs = {}
        local show_values = false
        if not s.text then
            head.status = "failed"
            msgs[#msgs + 1] = "cannot read " .. s.source
        else
            local errs = self:_errors(s)
            if #errs > 0 then
                head.status = "failed"
                for _, e in ipairs(errs) do
                    msgs[#msgs + 1] = "line " .. e.line .. ": " .. e.message
                end
            elseif s.parse.requires_gpu_next and self.config.vo == "gpu" then
                head.status = "unsupported"
                if s.parse.gpu_next_reason == "builtin" then
                    msgs[#msgs + 1] = "needs vo=gpu-next (calls "
                        .. s.parse.gpu_next_builtin
                        .. "(), which vo=gpu lacks)"
                else
                    msgs[#msgs + 1] = "needs vo=gpu-next (uses CONSTANT, DYNAMIC or uint parameters)"
                end
            else
                show_values = true
                if s.status then
                    head.status, head.message = s.status, s.message
                    if s.message then
                        msgs[#msgs + 1] = s.message
                    end
                end
                if #names[s.name] > 1 then
                    head.status = head.status or "ambiguous"
                    msgs[#msgs + 1] = "another loaded shader is also named " .. s.name .. "; its sliders change both"
                end
            end
        end
        head.message = head.message or msgs[1]
        for n, text in ipairs(msgs) do
            rows[#rows + 1] = {
                id = i .. "/m/" .. n,
                kind = "message",
                shader = i,
                message = text,
                status = head.status,
                selectable = false,
            }
        end
        if show_values then
            local keys = self:_visible(s)
            if #keys == 0 then
                rows[#rows + 1] = {
                    id = i .. "/m/" .. (#msgs + 1),
                    kind = "message",
                    shader = i,
                    message = "no tunable values",
                    selectable = false,
                }
            end
            for _, key in ipairs(keys) do
                rows[#rows + 1] = value_row(i, s, key, s.values[key])
            end
        end
    end
    return rows
end

local function split_id(id)
    local i, key = tostring(id):match("^(%d+)/([pd]/.+)$")
    if i then
        return tonumber(i), key
    end
    return tonumber(id), nil
end

function M:_value(id)
    local i, key = split_id(id)
    local s = i and self.shaders[i]
    return s, key and s and s.values[key], i
end

local function change_for(v, i)
    if v.kind == "param" then
        return { opts = true, recompile = v.recompile }
    end
    return { opts = false, rewrite = i, recompile = true }
end

local function merge(a, b)
    if not a then
        return b
    end
    if not b then
        return a
    end
    return { opts = a.opts or b.opts, rewrite = a.rewrite or b.rewrite, recompile = a.recompile or b.recompile }
end

local function assign(i, v, x)
    if x == nil then
        return nil
    end
    x = clamp(v, x)
    if x == v.current then
        return nil
    end
    v.current = x
    return change_for(v, i)
end

function M:step(id, direction, size)
    local _, v, i = self:_value(id)
    if not v then
        return nil
    end
    return assign(i, v, v.current + direction * (v[size] or v.normal))
end

function M:set(id, value)
    local _, v, i = self:_value(id)
    if not v then
        return nil
    end
    return assign(i, v, to_internal(v, value))
end

function M:reset(id)
    local s, v, i = self:_value(id)
    if v then
        return assign(i, v, v.default)
    end
    if not s then
        return nil
    end
    local change
    for _, key in ipairs(s.order) do
        local w = s.values[key]
        change = merge(change, assign(i, w, w.default))
    end
    return change
end

function M:values(i)
    local out = { params = {}, defines = {} }
    local s = self.shaders[i]
    if s then
        for _, key in ipairs(s.order) do
            local v = s.values[key]
            out[v.kind == "param" and "params" or "defines"][v.name] = to_external(v, v.current)
        end
    end
    return out
end

-- Every value of shader i in declaration order, params and #defines alike, for other scripts
-- (docs/api.md). ENUM values are names; an ENUM has no min or max.
function M:describe(i)
    local out = {}
    local s = self.shaders[i]
    if not s then
        return out
    end
    for _, key in ipairs(s.order) do
        local v = s.values[key]
        local e = {
            kind = v.kind,
            name = v.name,
            value = to_external(v, v.current),
            default = to_external(v, v.default),
            changed = v.current ~= v.default,
            desc = v.rec.desc,
        }
        if v.kind == "param" then
            e.type = v.rec.type
        else
            -- A #define is a whole number when every occurrence is written without . or e.
            e.type = v.rec.is_int and "int" or "float"
        end
        if v.is_enum then
            e.enum = {}
            for n, name in ipairs(v.rec.enum) do
                e.enum[n] = name
            end
        else
            e.min, e.max = v.rec.min, v.rec.max
        end
        out[#out + 1] = e
    end
    return out
end

function M:apply(i, values)
    local s = self.shaders[i]
    if not s then
        return nil
    end
    local change
    for kind, prefix in pairs({ params = "p/", defines = "d/" }) do
        for name, value in pairs(values[kind] or {}) do
            local v = s.values[prefix .. name]
            if v then
                change = merge(change, assign(i, v, to_internal(v, value)))
            end
        end
    end
    return change
end

function M:schema(i)
    local out = { params = {}, defines = {} }
    local s = self.shaders[i]
    if s and s.parse then
        for _, p in ipairs(s.parse.params) do
            out.params[p.name] = p
        end
        for _, d in ipairs(s.parse.defines) do
            out.defines[d.name] = d
        end
    end
    return out
end

function M:opts_entries()
    local out = {}
    for _, s in ipairs(self.shaders) do
        if s.parse and #self:_errors(s) == 0 and not (s.parse.requires_gpu_next and self.config.vo == "gpu") then
            for _, key in ipairs(s.order) do
                local v = s.values[key]
                if v.kind == "param" and v.current ~= v.default then
                    out[#out + 1] = { key = opts.key(s.name, v.name), value = opts.format_value(v.rec, v.current) }
                end
            end
        end
    end
    return out
end

function M:define_values(i)
    local s = self.shaders[i]
    if not s then
        return nil
    end
    local out, any = {}, false
    for _, key in ipairs(s.order) do
        local v = s.values[key]
        if v.kind == "define" and v.current ~= v.rec.default then
            out[v.name], any = v.current, true
        end
    end
    return any and out or nil
end

function M:set_status(i, status, message)
    local s = self.shaders[i]
    if s then
        s.status, s.message = status, status and message or nil
    end
end

function M:set_pending(id, flag)
    local s, v = self:_value(id)
    if s and v then
        local _, key = split_id(id)
        s.pending[key] = flag and true or nil
    end
end

function M.next_selectable(rows, from, delta)
    local n = #rows
    if n == 0 then
        return from
    end
    local target = from + delta
    if target < 1 then
        target = 1
    elseif target > n then
        target = n
    end
    local dir = delta >= 0 and 1 or -1
    for _, d in ipairs({ dir, -dir }) do
        local j = target
        while j >= 1 and j <= n do
            if rows[j].selectable then
                return j
            end
            j = j + d
        end
    end
    return from
end

return M
