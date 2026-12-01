-- Parses mpv user shaders: //!PARAM blocks and tunable #define lines. Pure: no mp, io or os.
-- The rules mirror mpv's own parsers; see docs/spec.md section 5.1 and
-- tests/fixtures/expected.lua for worked examples.

local M = {}

M.AUTO_NAMES = {
    PTS = true,
    chroma_offset_x = true,
    chroma_offset_y = true,
    min_luma = true,
    max_luma = true,
    max_cll = true,
    max_fall = true,
    scene_max_r = true,
    scene_max_g = true,
    scene_max_b = true,
    scene_avg = true,
    max_pq_y = true,
    avg_pq_y = true,
}

local CONSTANT_NAMES = {
    pi = true,
    m_pi = true,
    tau = true,
    two_pi = true,
    half_pi = true,
    e = true,
    eps = true,
    epsilon = true,
    flt_epsilon = true,
    flt_max = true,
    flt_min = true,
    inf = true,
    infinity = true,
    nan = true,
}

local BLOCK_STARTS = { PARAM = true, HOOK = true, TEXTURE = true, BUFFER = true }

local function trim(s)
    return (s:gsub("^%s+", ""):gsub("%s+$", ""))
end

-- A plain decimal number, as in the spec: [+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?
local function is_decimal(s)
    local mantissa = s:match("^(.-)[eE][+-]?%d+$") or s
    return mantissa:match("^[+-]?%d+%.?%d*$") ~= nil or mantissa:match("^[+-]?%.%d+$") ~= nil
end

local function is_integer(s)
    return s:match("^[+-]?%d+$") ~= nil
end

-- Splits text into lines without terminators; a trailing \r is removed from each line.
local function split_lines(text)
    local lines = {}
    for line in (text .. "\n"):gmatch("(.-)\n") do
        lines[#lines + 1] = (line:gsub("\r$", ""))
    end
    if text:sub(-1) == "\n" then
        lines[#lines] = nil -- the empty piece after the final newline
    end
    return lines
end

-- Position of the next "//!" at or after (line, col), or nil.
local function find_directive(lines, line, col)
    for i = line, #lines do
        local pos = lines[i]:find("//!", i == line and col or 1, true)
        if pos then
            return i, pos
        end
    end
    return nil
end

local function starts_directive(s)
    return s:match("^%s*//!") ~= nil
end

local function directive_word(s)
    local rest = s:match("^%s*//!(.*)$") or ""
    local word, args = rest:match("^(%S*)%s*(.-)%s*$")
    return word or "", args or ""
end

-- Next line at or after `from` that starts a block, for error recovery.
local function resync(lines, from)
    for i = from, #lines do
        if starts_directive(lines[i]) and BLOCK_STARTS[(directive_word(lines[i]))] then
            return i, lines[i]:find("//!", 1, true)
        end
    end
    return nil
end

local function parse_type(args)
    local words = {}
    for w in args:gmatch("%S+") do
        words[#words + 1] = w
    end
    local i, is_enum, qualifier = 1, false, nil
    if words[i] == "ENUM" then
        is_enum, i = true, i + 1
    end
    if words[i] == "DEFINE" then
        if words[i + 1] then
            return nil, "bad_type"
        end
        return { type = "define", is_enum = is_enum }
    end
    if words[i] == "DYNAMIC" or words[i] == "CONSTANT" then
        qualifier, i = words[i]:lower(), i + 1
    end
    local ty = words[i]
    if (ty ~= "float" and ty ~= "int" and ty ~= "uint") or words[i + 1] then
        return nil, "bad_type"
    end
    if is_enum and ty ~= "int" then
        return nil, "enum_type"
    end
    return { type = ty, qualifier = qualifier, is_enum = is_enum }
end

local function parse_value(ty, s)
    s = trim(s)
    if ty == "float" then
        return is_decimal(s) and tonumber(s) or nil
    end
    return is_integer(s) and tonumber(s) or nil
end

-- Parses one PARAM block whose "//!PARAM" sits at (line, col). Returns the param (or nil),
-- an error (or nil), and the position where the next block starts (or nil at end of file).
local function parse_param(lines, line, col)
    local start = line
    local name = trim(lines[line]:sub(col + #"//!PARAM"))
    local p = { name = name, line = start }
    local spec = nil
    local function fail(kind, at, message)
        return nil, { kind = kind, line = at, message = message }, resync(lines, at + 1)
    end

    -- Headers. Blank lines between them are allowed (mpv skips them).
    local i = line + 1
    while i <= #lines do
        local s = lines[i]
        if starts_directive(s) then
            local word, args = directive_word(s)
            if word == "DESC" then
                p.desc = args ~= "" and args or nil
            elseif word == "TYPE" then
                local ty, err = parse_type(args)
                if not ty then
                    return fail(err, i, "bad TYPE '" .. args .. "'")
                end
                spec = ty
            elseif word == "MINIMUM" or word == "MAXIMUM" then
                if not is_decimal(args) then
                    return fail("bad_bound", i, "bad " .. word .. " '" .. args .. "'")
                end
                p[word == "MINIMUM" and "min" or "max"] = tonumber(args)
            else
                return fail("unknown_directive", i, "unknown directive '" .. word .. "' in PARAM " .. name)
            end
            i = i + 1
        elseif trim(s) == "" then
            i = i + 1
        else
            break
        end
    end

    if i > #lines then
        return nil, { kind = "missing_value", line = start, message = "PARAM " .. name .. " has no value" }, nil
    end
    if not spec then
        return fail("missing_type", start, "PARAM " .. name .. " has no TYPE")
    end

    p.type, p.qualifier = spec.type, spec.qualifier
    if spec.is_enum then
        local names, j = {}, i
        while j <= #lines and not starts_directive(lines[j]) do
            local n = trim(lines[j])
            if n ~= "" then
                names[#names + 1] = n
            end
            j = j + 1
        end
        p.enum, p.default, p.min, p.max = names, 0, 0, #names - 1
        local next_line, next_col = find_directive(lines, j, 1)
        return p, nil, next_line, next_col
    end

    -- The value is the first body line; it ends at a "//!" on the same line, like any body.
    local value_text = lines[i]
    local cut = value_text:find("//!", 1, true)
    if cut then
        value_text = value_text:sub(1, cut - 1)
    end
    local v = parse_value(p.type, value_text)
    if v == nil then
        return fail("bad_value", i, "bad value '" .. trim(value_text) .. "' for " .. p.type)
    end
    if p.type == "uint" and p.min == nil then
        p.min = 0
    end
    if (p.min and v < p.min) or (p.max and v > p.max) then
        return fail("bad_value", i, "default " .. trim(value_text) .. " is outside its bounds")
    end
    p.default = v

    local next_line, next_col
    if cut then
        next_line, next_col = i, cut
    else
        next_line, next_col = find_directive(lines, i + 1, 1)
    end
    local stop = next_line or (#lines + 1)
    for j = i + 1, stop - 1 do
        if trim(lines[j]) ~= "" then
            return p,
                { kind = "trailing_text", line = j, message = "text after the default value of " .. name },
                next_line,
                next_col
        end
    end
    if next_line and next_line > i and trim(lines[next_line]:sub(1, next_col - 1)) ~= "" then
        return p,
            { kind = "trailing_text", line = next_line, message = "text after the default value of " .. name },
            next_line,
            next_col
    end
    return p, nil, next_line, next_col
end

local function parse_bounds(desc, d)
    local inner = desc and desc:match("%[(.-)%]")
    if not inner then
        return
    end
    local lo, hi = inner:match("^%s*([^,]+),%s*(.-)%s*$")
    if lo and is_decimal(trim(lo)) and is_decimal(trim(hi)) then
        d.min, d.max = tonumber(trim(lo)), tonumber(trim(hi))
        return
    end
    local op, num = inner:match("^%s*([<>]=?)%s*(%S+)%s*$")
    if op and is_decimal(num) then
        local n = tonumber(num)
        if op:sub(1, 1) == ">" then
            d.min = n
            d.min_exclusive = op == ">" or nil
        else
            d.max = n
            d.max_exclusive = op == "<" or nil
        end
    end
end

-- Reads one body line of a hook pass and records a #define occurrence.
local function scan_define(s, lineno, occurrences, order)
    local name, rest = s:match("^%s*#%s*define%s+([A-Za-z_][A-Za-z0-9_]*)(.*)$")
    if not name then
        return
    end
    local occ = { line = lineno }
    if rest:sub(1, 1) == "(" then
        occ.kind = "macro"
    else
        local value, comment = rest:match("^(.-)//(.*)$")
        value = trim(value or rest)
        occ.desc = comment and trim(comment) or nil
        if occ.desc == "" then
            occ.desc = nil
        end
        if is_decimal(value) then
            occ.kind, occ.value = "number", tonumber(value)
            occ.is_int = not value:find("[%.eE]")
        else
            occ.kind = "expression"
        end
    end
    if not occurrences[name] then
        occurrences[name] = {}
        order[#order + 1] = name
    end
    table.insert(occurrences[name], occ)
end

local function resolve_defines(occurrences, order)
    local defines, skipped = {}, {}
    for _, name in ipairs(order) do
        local occs = occurrences[name]
        local first = occs[1]
        local reason
        local numbers, others = 0, 0
        for _, o in ipairs(occs) do
            if o.kind == "macro" then
                reason = reason or "macro"
            elseif o.kind == "number" then
                numbers = numbers + 1
            else
                others = others + 1
            end
        end
        if not reason and CONSTANT_NAMES[name:lower()] then
            reason = "constant"
        end
        if not reason then
            if numbers == 0 then
                reason = "expression"
            elseif others > 0 then
                reason = "conflict"
            else
                for _, o in ipairs(occs) do
                    if o.value ~= first.value then
                        reason = "conflict"
                    end
                end
            end
        end
        if reason then
            skipped[#skipped + 1] = { name = name, reason = reason, line = first.line }
        else
            local d = { name = name, is_int = true, default = first.value, desc = first.desc, lines = {} }
            for _, o in ipairs(occs) do
                d.lines[#d.lines + 1] = o.line
                d.is_int = d.is_int and o.is_int
            end
            parse_bounds(d.desc, d)
            defines[#defines + 1] = d
        end
    end
    table.sort(skipped, function(a, b)
        return a.line < b.line
    end)
    return defines, skipped
end

-- Functions libplacebo provides to user shaders and mpv's vo=gpu does not.
local GPU_NEXT_BUILTINS = { "linearize", "delinearize" }
local GLSL_TYPE = { float = true, double = true, int = true, uint = true, bool = true, void = true }

-- The first gpu-next-only builtin the shader calls without defining it, or nil. Comments are
-- ignored (shaders often mention these functions in their notes); a definition like
-- "vec4 linearize(vec4 c)" means the shader brings its own and runs on vo=gpu.
local function gpu_next_builtin(text)
    local code = text:gsub("/%*.-%*/", " "):gsub("//[^\n]*", "")
    for _, name in ipairs(GPU_NEXT_BUILTINS) do
        if code:find("%f[%w_]" .. name .. "%s*%(") then
            local defined = false
            for word in code:gmatch("([%a_][%w_]*)%s+" .. name .. "%s*%(") do
                if GLSL_TYPE[word] or word:match("^[biud]?vec[234]$") then
                    defined = true
                end
            end
            if not defined then
                return name
            end
        end
    end
    return nil
end

-- requires_gpu_next: the shader cannot run on vo=gpu. gpu_next_reason says why: "params"
-- (CONSTANT, DYNAMIC or uint params: vo=gpu rejects the file) or "builtin" (it calls
-- gpu_next_builtin, e.g. "linearize": vo=gpu loads the file but the GLSL does not compile).
function M.parse(text)
    local result =
        { params = {}, auto = {}, defines = {}, skipped_defines = {}, errors = {}, requires_gpu_next = false }
    if type(text) ~= "string" then
        return result
    end
    text = text:gsub("^\239\187\191", "")
    local lines = split_lines(text)
    local seen, occurrences, order = {}, {}, {}

    local line, col = find_directive(lines, 1, 1)
    while line do
        local word = directive_word(lines[line]:sub(col))
        if word == "PARAM" then
            local p, err, next_line, next_col = parse_param(lines, line, col)
            if err then
                result.errors[#result.errors + 1] = err
            end
            if p then
                if seen[p.name] then
                    result.errors[#result.errors + 1] =
                        { kind = "duplicate", line = p.line, message = "PARAM " .. p.name .. " is declared twice" }
                elseif M.AUTO_NAMES[p.name] then
                    seen[p.name] = true
                    result.auto[#result.auto + 1] = p.name
                else
                    seen[p.name] = true
                    result.params[#result.params + 1] = p
                    if p.qualifier or p.type == "uint" then
                        result.requires_gpu_next = true
                        result.gpu_next_reason = "params"
                    end
                end
            end
            line, col = next_line, next_col
        else
            -- A hook pass (or texture/buffer): headers are lines that start with //!; a blank
            -- line or any other line starts the body, which ends at the next //! anywhere.
            local i = line + 1
            while i <= #lines and starts_directive(lines[i]) do
                i = i + 1
            end
            local next_line, next_col = find_directive(lines, i, 1)
            if word ~= "TEXTURE" and word ~= "BUFFER" then
                local stop = next_line or (#lines + 1)
                for j = i, stop - 1 do
                    scan_define(lines[j], j, occurrences, order)
                end
                if next_line and next_line >= i then
                    scan_define(lines[next_line]:sub(1, next_col - 1), next_line, occurrences, order)
                end
            end
            line, col = next_line, next_col
        end
    end

    result.defines, result.skipped_defines = resolve_defines(occurrences, order)
    if not result.requires_gpu_next then
        local builtin = gpu_next_builtin(text)
        if builtin then
            result.requires_gpu_next = true
            result.gpu_next_reason = "builtin"
            result.gpu_next_builtin = builtin
        end
    end
    return result
end

function M.format_number(v, is_int)
    if is_int then
        return string.format("%d", math.floor(v + 0.5))
    end
    local s = string.format("%.6g", v)
    if not s:find("[%.eEn]") then
        s = s .. ".0"
    end
    return s
end

function M.rewrite_defines(text, values)
    local targets = {}
    for _, d in ipairs(M.parse(text).defines) do
        local v = values[d.name]
        if v ~= nil then
            for _, l in ipairs(d.lines) do
                targets[l] = { name = d.name, literal = M.format_number(v, d.is_int) }
            end
        end
    end
    if next(targets) == nil then
        return text
    end
    local bom = text:match("^\239\187\191") or ""
    local body = text:sub(#bom + 1)
    local out, n, pos = {}, 0, 1
    while pos <= #body do
        local nl = body:find("\n", pos, true)
        local line = nl and body:sub(pos, nl) or body:sub(pos)
        n = n + 1
        local target = targets[n]
        if target then
            -- The value stops at whitespace or a // comment written right after it.
            local head, _, tail = line:match("^(%s*#%s*define%s+" .. target.name .. "%s+)([^%s/]+)(.*)$")
            if head then
                line = head .. target.literal .. tail
            end
        end
        out[#out + 1] = line
        pos = nl and nl + 1 or #body + 1
    end
    return bom .. table.concat(out)
end

return M
