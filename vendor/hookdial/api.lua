-- hookdial/api.lua -- pure: what other scripts see and send (docs/api.md, spec section 10).
-- Parses script-message commands, resolves shader and value names against the model, and
-- builds the published shaders list. No mp, io or os.

local M = {}

M.VERSION = 1

local SIZES = { fine = true, normal = true, coarse = true }

-- Commands and the arguments they need: the names are the fields of the parsed command.
local SHAPES = {
    publish = { "state" },
    set = { "shader", "name", "value" },
    step = { "shader", "name", "direction" },
    reset = { "shader" },
    ["preset-save"] = { "shader", "preset" },
    ["preset-load"] = { "shader", "preset" },
    ["preset-delete"] = { "shader", "preset" },
}

-- Parses one command from its script-message arguments. Returns a table with `op` and the
-- fields above, or nil and a message.
function M.parse(op, args)
    local shape = SHAPES[op]
    if not shape then
        return nil, "unknown command " .. tostring(op)
    end
    local cmd = { op = op }
    for n, field in ipairs(shape) do
        local a = args[n]
        if a == nil or a == "" then
            return nil, op .. ": missing " .. field
        end
        cmd[field] = a
    end
    if op == "publish" and cmd.state ~= "on" and cmd.state ~= "off" then
        return nil, "publish: expected on or off, got " .. cmd.state
    elseif op == "step" then
        local d = tonumber(cmd.direction)
        if d ~= 1 and d ~= -1 then
            return nil, "step: direction must be 1 or -1, got " .. cmd.direction
        end
        cmd.direction = d
        cmd.size = args[4] or "normal"
        if not SIZES[cmd.size] then
            return nil, "step: size must be fine, normal or coarse, got " .. cmd.size
        end
    elseif op == "reset" then
        cmd.name = args[2] ~= "" and args[2] or nil
    end
    return cmd
end

-- Finds shader `ref` in model m: a 1-based index, or a name that only one loaded shader has.
-- Returns the index, or nil and a message.
function M.find_shader(m, ref)
    local n = tonumber(ref)
    if n then
        if m.shaders[n] and n == math.floor(n) then
            return n
        end
        return nil, "no shader at index " .. ref
    end
    local found, count = nil, 0
    for i, s in ipairs(m.shaders) do
        if s.name == ref then
            found, count = found or i, count + 1
        end
    end
    if count == 0 then
        return nil, "no loaded shader named " .. ref
    elseif count > 1 then
        return nil, count .. " loaded shaders are named " .. ref .. "; use its index"
    end
    return found
end

-- The model row id of value `name` in shader i: a //!PARAM first, else a #define. A "p/" or
-- "d/" prefix picks one when both have the name. Returns the id, or nil and a message.
function M.value_id(m, i, name)
    local s = m.shaders[i]
    local values = s and s.values or {}
    local key
    if name:match("^[pd]/") then
        key = values[name] and name
    else
        key = (values["p/" .. name] and "p/" .. name) or (values["d/" .. name] and "d/" .. name)
    end
    if not key then
        return nil, (s and s.name or "shader " .. i) .. " has no value named " .. name
    end
    return i .. "/" .. key
end

-- The published list: one entry per loaded shader, in glsl-shaders order. files[i] holds
-- the shader's `path` (what is in glsl-shaders) and `source` (the user's file).
function M.snapshot(m, files)
    local heads = {}
    for _, row in ipairs(m:rows()) do
        if row.kind == "shader" then
            heads[row.shader] = row
        end
    end
    local out = {}
    for i, s in ipairs(m.shaders) do
        local head = heads[i] or {}
        local f = files[i] or {}
        out[i] = {
            name = s.name,
            path = f.path or s.path,
            source = f.source or s.source,
            status = head.status,
            message = head.message,
            values = m:describe(i),
        }
    end
    return out
end

return M
