-- What the shader picker shows next to a file it knows: its GPU cost class and, for shaders from
-- hookdial's catalogue, a one-line description. Pure: the caller reads files and parses JSON.
-- See docs/spec.md section 5.10.
--
-- shader-info.json (beside main.lua; catalogue/tools/shader_info.py writes it) maps a key to
-- { cost = "light"|"medium"|"heavy"|"none", desc = "..." }. The key is reload.hash of the file's
-- text with CRLF line endings as LF, so a shader is known by what it contains, whatever its name.

local M = {}

M.MAX_BYTES = 16 * 1024 * 1024 -- larger files are not read for this (none in the catalogue comes near)
M.DESC_CHARS = 60

local COST_TEXT = { light = "light", medium = "medium", heavy = "heavy", none = "no GPU cost" }

-- The shaders table from shader-info.json's text, or nil when it is missing or not schema 1.
function M.load(text, parse_json)
    if type(text) ~= "string" then
        return nil
    end
    local doc = parse_json(text)
    if type(doc) ~= "table" or doc.schema ~= 1 or type(doc.shaders) ~= "table" then
        return nil
    end
    return doc.shaders
end

-- The key a file's text is known by.
function M.key(text, hash)
    return hash((text:gsub("\r\n", "\n")))
end

-- Cuts s to n characters (not bytes: descriptions may hold non-ASCII), with "…" when cut.
local function cut(s, n)
    local chars = {}
    for ch in s:gmatch("[%z\1-\127\194-\244][\128-\191]*") do
        chars[#chars + 1] = ch
        if #chars > n then
            return table.concat(chars, "", 1, n - 1) .. "…"
        end
    end
    return s
end

-- "  ·  light  ·  description" for a known shader's entry, "" for nil or an empty entry.
function M.suffix(entry)
    if type(entry) ~= "table" then
        return ""
    end
    local out = ""
    if COST_TEXT[entry.cost] then
        out = "  ·  " .. COST_TEXT[entry.cost]
    end
    if type(entry.desc) == "string" and entry.desc ~= "" then
        out = out .. "  ·  " .. cut(entry.desc, M.DESC_CHARS)
    end
    return out
end

return M
