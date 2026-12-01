-- hookdial/presets.lua — the preset store (docs/spec.md section 5.4).
-- Pure module: no mp, mp.utils, io or os; no global state.

local M = {}

local MAX_NAME_BYTES = 64

-- name helpers -------------------------------------------------------------------------------

-- Returns the trimmed name, or nil when it is not a valid preset name.
local function clean_name(name)
    if type(name) ~= "string" then
        return nil
    end
    local trimmed = name:match("^%s*(.-)%s*$")
    local bytes = #trimmed
    if bytes < 1 or bytes > MAX_NAME_BYTES then
        return nil
    end
    return trimmed
end

local function deep_copy(v)
    if type(v) ~= "table" then
        return v
    end
    local copy = {}
    for k, item in pairs(v) do
        copy[k] = deep_copy(item)
    end
    return copy
end

local function empty_values()
    return { params = {}, defines = {} }
end

-- Store --------------------------------------------------------------------------------------

function M.new()
    return { presets = {} }
end

function M.names(store, shader_name)
    local out = {}
    local by_shader = store.presets[shader_name]
    if not by_shader then
        return out
    end
    for name in pairs(by_shader) do
        out[#out + 1] = name
    end
    table.sort(out, function(a, b)
        local la, lb = a:lower(), b:lower()
        if la ~= lb then
            return la < lb
        end
        return a < b
    end)
    return out
end

function M.get(store, shader_name, name)
    local by_shader = store.presets[shader_name]
    local key = clean_name(name)
    if not by_shader or not key then
        return nil
    end
    local values = by_shader[key]
    if not values then
        return nil
    end
    return deep_copy(values)
end

function M.put(store, shader_name, name, values)
    local trimmed = clean_name(name)
    if not trimmed then
        error("invalid preset name", 0)
    end
    local by_shader = store.presets[shader_name]
    if not by_shader then
        by_shader = {}
        store.presets[shader_name] = by_shader
    end
    by_shader[trimmed] = deep_copy(values)
end

function M.remove(store, shader_name, name)
    local by_shader = store.presets[shader_name]
    local key = clean_name(name)
    if not by_shader or not key or by_shader[key] == nil then
        return false
    end
    by_shader[key] = nil
    if next(by_shader) == nil then
        store.presets[shader_name] = nil
    end
    return true
end

-- JSON table form ----------------------------------------------------------------------------

-- Numbers go out as %.9g strings: mpv's utils.format_json prints floats with %f and would
-- turn 1e-7 into "0.000000". ENUM values are already strings and pass through.
local function encode_map(map)
    local out = {}
    for k, v in pairs(map or {}) do
        if type(v) == "number" then
            out[k] = string.format("%.9g", v)
        else
            out[k] = v
        end
    end
    return out
end

function M.to_table(store)
    local out = { version = 1, presets = {} }
    for shader_name, by_shader in pairs(store.presets) do
        local encoded = {}
        for name, values in pairs(by_shader) do
            encoded[name] = {
                params = encode_map(values.params),
                defines = encode_map(values.defines),
            }
        end
        out.presets[shader_name] = encoded
    end
    return out
end

-- Values are kept as written: a number or a string. Strings are converted in fit, which
-- knows whether a param is numeric or an ENUM (an ENUM name may look like a number).
-- Returns the values, or nil when params/defines is present but not a table; bad single
-- values are dropped and reported through warn.
local function decode_values(tbl, warn)
    local values = empty_values()
    for _, part in ipairs({ "params", "defines" }) do
        local map = tbl[part]
        if map ~= nil and type(map) ~= "table" then
            return nil
        end
        for k, v in pairs(map or {}) do
            if type(k) == "string" and (type(v) == "number" or type(v) == "string") then
                values[part][k] = v
            else
                warn(part .. " entry " .. tostring(k))
            end
        end
    end
    return values
end

function M.from_table(tbl)
    if type(tbl) ~= "table" then
        return M.new(), {}
    end
    if tbl.version ~= 1 then
        return M.new(), { "unsupported presets version " .. tostring(tbl.version) }
    end

    local store = M.new()
    local warnings = {}
    if type(tbl.presets) ~= "table" then
        return store, warnings
    end

    for shader_name, by_shader in pairs(tbl.presets) do
        if type(shader_name) ~= "string" or shader_name == "" or type(by_shader) ~= "table" then
            warnings[#warnings + 1] = "dropping malformed shader entry " .. tostring(shader_name)
        else
            for name, values_tbl in pairs(by_shader) do
                local where = shader_name .. "/" .. tostring(name)
                local trimmed = clean_name(name)
                local values = type(values_tbl) == "table"
                        and decode_values(values_tbl, function(what)
                            warnings[#warnings + 1] = "dropping bad value in preset " .. where .. ": " .. what
                        end)
                    or nil
                if not trimmed or not values then
                    warnings[#warnings + 1] = "dropping malformed preset " .. where
                elseif store.presets[shader_name] and store.presets[shader_name][trimmed] then
                    warnings[#warnings + 1] = "dropping duplicate preset " .. where
                else
                    M.put(store, shader_name, trimmed, values)
                end
            end
        end
    end
    return store, warnings
end

-- Fitting presets to a schema -----------------------------------------------------------------

local function round_int(v)
    return math.floor(v + 0.5)
end

-- Clamp to the bounds; a value that lands on an exclusive bound is invalid.
-- Returns the fitted number, or nil when bad_value.
local function fit_number(v, min, max, min_exclusive, max_exclusive)
    if v ~= v or v == math.huge or v == -math.huge then
        return nil
    end
    if min ~= nil and v < min then
        v = min
    end
    if max ~= nil and v > max then
        v = max
    end
    if min_exclusive and min ~= nil and v <= min then
        return nil
    end
    if max_exclusive and max ~= nil and v >= max then
        return nil
    end
    return v
end

-- A number, or a string tonumber accepts; nil otherwise.
local function as_number(value)
    if type(value) == "number" then
        return value
    end
    if type(value) == "string" then
        return tonumber(value)
    end
    return nil
end

local function fit_param(p, value)
    if p.enum then
        -- An exact name first (names may look like numbers), then an integer index.
        for _, enum_name in ipairs(p.enum) do
            if enum_name == value then
                return value
            end
        end
        local n = as_number(value)
        if n and n == math.floor(n) and p.enum[n + 1] then
            return p.enum[n + 1]
        end
        return nil
    end
    local v = as_number(value)
    if v == nil then
        return nil
    end
    if p.type == "int" or p.type == "uint" or p.type == "define" then
        v = round_int(v)
    end
    return fit_number(v, p.min, p.max, p.min_exclusive, p.max_exclusive)
end

local function fit_define(d, value)
    local v = as_number(value)
    if v == nil then
        return nil
    end
    if d.is_int then
        v = round_int(v)
    end
    return fit_number(v, d.min, d.max, d.min_exclusive, d.max_exclusive)
end

function M.fit(values, schema)
    schema = schema or {}
    local schema_params = schema.params or {}
    local schema_defines = schema.defines or {}
    local fitted = empty_values()
    local skipped = {}
    local src = values or {}

    for name, value in pairs(src.params or {}) do
        local p = schema_params[name]
        if not p then
            skipped[#skipped + 1] = { kind = "param", name = name, reason = "unknown" }
        else
            local fitted_value = fit_param(p, value)
            if fitted_value == nil then
                skipped[#skipped + 1] = { kind = "param", name = name, reason = "bad_value" }
            else
                fitted.params[name] = fitted_value
            end
        end
    end

    for name, value in pairs(src.defines or {}) do
        local d = schema_defines[name]
        if not d then
            skipped[#skipped + 1] = { kind = "define", name = name, reason = "unknown" }
        else
            local fitted_value = fit_define(d, value)
            if fitted_value == nil then
                skipped[#skipped + 1] = { kind = "define", name = name, reason = "bad_value" }
            else
                fitted.defines[name] = fitted_value
            end
        end
    end

    table.sort(skipped, function(a, b)
        if a.kind ~= b.kind then
            return a.kind > b.kind -- params before defines
        end
        return a.name < b.name
    end)
    return fitted, skipped
end

return M
