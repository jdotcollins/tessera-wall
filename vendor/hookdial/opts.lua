-- glsl-shader-opts helpers: shader names, keys and the option string. Pure: no mp, io or os.
-- See docs/spec.md section 5.2.

local M = {}

function M.shader_name(path)
    local base = path:match("[^/\\]*$") or path
    local dots, rest = base:match("^(%.*)(.*)$")
    local stem = rest:match("^(.*)%.[^.]+$")
    if not stem or stem == "" and rest:sub(1, 1) == "." then
        return base
    end
    return dots .. stem
end

function M.key(shader_name, param_name)
    return shader_name .. "/" .. param_name
end

function M.format_value(param, value)
    if param.enum then
        if type(value) == "string" then
            return value
        end
        return param.enum[value + 1]
    end
    if param.type == "float" then
        return string.format("%.9g", value)
    end
    return string.format("%d", math.floor(value + 0.5))
end

function M.parse_list(str)
    local out = {}
    if not str or str == "" then
        return out
    end
    for item in (str .. ","):gmatch("(.-),") do
        if item ~= "" then
            local k, v = item:match("^([^=]*)=(.*)$")
            out[#out + 1] = { key = k or item, value = v or "" }
        end
    end
    return out
end

function M.normalize(entries)
    local out = {}
    for _, e in ipairs(entries) do
        for i = #out, 1, -1 do
            if out[i].key == e.key then
                table.remove(out, i)
            end
        end
        out[#out + 1] = { key = e.key, value = e.value }
    end
    return out
end

function M.build(baseline, ours)
    local all = {}
    for _, e in ipairs(baseline) do
        all[#all + 1] = e
    end
    for _, e in ipairs(ours) do
        all[#all + 1] = e
    end
    local parts = {}
    for _, e in ipairs(M.normalize(all)) do
        parts[#parts + 1] = e.key .. "=" .. e.value
    end
    return table.concat(parts, ",")
end

function M.effective(baseline, shader_name, param_name)
    local scoped, found = M.key(shader_name, param_name), nil
    for _, e in ipairs(baseline) do
        if e.key == scoped or e.key == param_name then
            found = e.value
        end
    end
    return found
end

function M.same(a, b)
    local na, nb = M.normalize(a), M.normalize(b)
    if #na ~= #nb then
        return false
    end
    for i = 1, #na do
        if na[i].key ~= nb[i].key or na[i].value ~= nb[i].value then
            return false
        end
    end
    return true
end

return M
