-- Shader copies, glsl-shaders swaps and file polling. Talks to mpv. See docs/spec.md section 5.6.

local M = {}
M.__index = M

local COPY_PATTERN = "%.hd(%d+)x%x+$"
local MAX_AGE = 24 * 60 * 60
local RECENT = 8

-- The system temp folder, used flat.
function M.temp_dir()
    local dir = os.getenv("TEMP") or os.getenv("TMP") or os.getenv("TMPDIR") or "/tmp"
    return (dir:gsub("[/\\]+$", ""))
end

-- Basename with only the last extension removed, leading dots kept (mpv's mp_strip_ext).
-- Same rule as opts.shader_name; duplicated because modules don't require each other.
local function stem(path)
    local base = path:match("[^/\\]*$") or path
    local dots, rest = base:match("^(%.*)(.*)$")
    local s = rest:match("^(.*)%.[^.]+$")
    if not s or s == "" and rest:sub(1, 1) == "." then
        return base
    end
    return dots .. s
end

local function join(dir, name)
    local sep = dir:find("\\", 1, true) and not dir:find("/", 1, true) and "\\" or "/"
    return dir .. sep .. name
end

local function list_key(list)
    return table.concat(list, "\n")
end

function M.new(config)
    local self = setmetatable({}, M)
    self.mp = assert(config.mp, "reload.new needs mp")
    self.utils = assert(config.utils, "reload.new needs utils")
    self.dir = (config.dir and config.dir ~= "") and config.dir:gsub("[/\\]+$", "") or M.temp_dir()
    self.session = tostring(config.session or 0)
    self.interval = config.interval or 0.5
    self.now = config.now or os.time
    self.copies = {} -- copy path -> source path
    self.recent = {} -- list keys of recent swaps, oldest first
    self.watched = nil
    self.timer = nil
    return self
end

-- True for "/x", "C:\x", "C:/x" and "\\server\x". expand-path gives a relative path for ~~
-- when mpv runs without a config folder (--no-config).
function M.is_absolute(path)
    return path:match("^[/\\]") ~= nil or path:match("^%a:[/\\]") ~= nil
end

-- Makes sure dir exists, creating it and any missing parents. mpv's Lua API has no mkdir,
-- so this runs the system's (cmd's mkdir on Windows, mkdir -p elsewhere). Returns true, or
-- false and a message.
function M:ensure_dir(dir)
    local info = self.utils.file_info(dir)
    if info then
        if info.is_dir then
            return true
        end
        return false, dir .. " is a file"
    end
    local args
    if package.config:sub(1, 1) == "\\" then
        args = { "cmd", "/d", "/c", "mkdir", (dir:gsub("/", "\\")) }
    else
        args = { "mkdir", "-p", dir }
    end
    pcall(self.mp.command_native, {
        name = "subprocess",
        args = args,
        playback_only = false,
        capture_stdout = true,
        capture_stderr = true,
    })
    info = self.utils.file_info(dir)
    if info and info.is_dir then
        return true
    end
    return false, "cannot create " .. dir
end

function M:expand(path)
    local ok, out = pcall(self.mp.command_native, { "expand-path", path })
    return ok and type(out) == "string" and out or path
end

-- Content of a file, or nil when it can't be read.
function M:read(path)
    local f = io.open(self:expand(path), "rb")
    if not f then
        return nil
    end
    local text = f:read("*a")
    f:close()
    return text
end

-- Shader files in dir and in its direct subfolders (shader packs such as Anime4K keep theirs
-- in one), as paths relative to dir with "/" between folder and file, sorted without regard
-- to case. Shaders end in .glsl or .hook. Hidden files and folders are skipped. An empty list
-- when dir can't be read.
local SHADER_EXT = { glsl = true, hook = true }

local function is_shader(name)
    local ext = name:match("%.([^.]+)$")
    return name:sub(1, 1) ~= "." and ext ~= nil and SHADER_EXT[ext:lower()] == true
end

function M:list_shaders(dir)
    local root = self:expand(dir):gsub("[/\\]+$", "")
    local found = {}
    for _, name in ipairs(self.utils.readdir(root, "files") or {}) do
        if is_shader(name) then
            found[#found + 1] = name
        end
    end
    for _, sub in ipairs(self.utils.readdir(root, "dirs") or {}) do
        if sub:sub(1, 1) ~= "." then
            for _, name in ipairs(self.utils.readdir(join(root, sub), "files") or {}) do
                if is_shader(name) then
                    found[#found + 1] = sub .. "/" .. name
                end
            end
        end
    end
    table.sort(found, function(a, b)
        local la, lb = a:lower(), b:lower()
        if la ~= lb then
            return la < lb
        end
        return a < b
    end)
    return found
end

-- 16 hex digits from two 32-bit rolling hashes. Plain arithmetic whose products stay under 2^53,
-- so it is exact in doubles on Lua 5.1, 5.2 and LuaJIT alike (no bit library, no integers).
local TWO32 = 4294967296
local function hash(s)
    local h1, h2 = 5381, 7919
    local byte = string.byte
    for at = 1, #s, 4096 do
        local bytes = { byte(s, at, math.min(at + 4095, #s)) }
        for k = 1, #bytes do
            local b = bytes[k]
            h1 = (h1 * 33 + b) % TWO32
            h2 = (h2 * 65599 + b) % TWO32
        end
    end
    -- In 16-bit halves: Lua 5.1 formats %x through a C long, 32 bits on Windows, so a value above
    -- 2^31 would not print right.
    local function hex(h)
        return string.format("%04x%04x", math.floor(h / 65536), h % 65536)
    end
    return hex(h1) .. hex(h2)
end
M.hash = hash

-- Writes text to a copy and returns its path, or nil and a message. The name comes from the
-- source and the text, so the same values give the same file again. mpv on gpu-next keeps memory
-- for every shader text and every shader path it has loaded, for as long as it runs; a name per
-- change made a slider drag grow the player without end, while a text it has seen at a path it
-- has seen costs nothing. The file is written even when it exists: that refreshes its time, so
-- another player's cleanup never takes a copy in use for a stale one, and restores a copy
-- deleted from outside.
function M:copy(source, text)
    local path = join(self.dir, stem(source) .. ".hd" .. self.session .. "x" .. hash(source .. "\0" .. text))
    local f, err = io.open(path, "wb")
    if not f then
        return nil, err
    end
    local ok, werr = f:write(text)
    f:close()
    if not ok then
        os.remove(path)
        return nil, werr
    end
    self.copies[path] = source
    return path
end

function M:source_of(path)
    return self.copies[path] or path
end

function M:is_ours(path)
    return self.copies[path] ~= nil
end

-- Replaces entry index of glsl-shaders with path. When old is given and entry index is not
-- old (the list changed under us), the entry equal to old is replaced instead; returns false
-- when there is none. A copy that drops out of the list is deleted.
function M:swap(index, path, old)
    local list = self.mp.get_property_native("glsl-shaders") or {}
    if old and list[index] ~= old then
        index = nil
        for i, p in ipairs(list) do
            if p == old then
                index = i
                break
            end
        end
    end
    if not index or not list[index] then
        return false
    end
    local replaced = list[index]
    list[index] = path
    self.recent[#self.recent + 1] = list_key(list)
    if #self.recent > RECENT then
        table.remove(self.recent, 1)
    end
    self.mp.set_property_native("glsl-shaders", list)
    if replaced ~= path and self.copies[replaced] then
        local still = false
        for _, p in ipairs(list) do
            still = still or p == replaced
        end
        if not still then
            os.remove(replaced)
            self.copies[replaced] = nil
        end
    end
    return true
end

-- Deletes this session's copies that are not in glsl-shaders now: a copy whose swap failed,
-- or one an outside change took out of the list. Reads the current list rather than taking
-- one, because property observers can deliver an older list than the one swap just set.
-- Returns how many were deleted.
function M:prune()
    local inlist = {}
    for _, p in ipairs(self.mp.get_property_native("glsl-shaders") or {}) do
        inlist[p] = true
    end
    local n = 0
    for path in pairs(self.copies) do
        if not inlist[path] then
            os.remove(path)
            self.copies[path] = nil
            n = n + 1
        end
    end
    return n
end

-- True when list is one this module set, so main can ignore the property change it caused.
-- A match is consumed with every older entry, so a later change from outside that happens
-- to recreate one of these lists is not mistaken for ours.
function M:caused(list)
    local key = list_key(list or {})
    for i, k in ipairs(self.recent) do
        if k == key then
            for _ = 1, i do
                table.remove(self.recent, 1)
            end
            return true
        end
    end
    return false
end

-- sources: { { source = path, text = last loaded text } }, indexed like the shader list.
function M:watch(sources, on_change)
    self:unwatch()
    self.watched = {}
    for i, s in ipairs(sources) do
        local info = self.utils.file_info(self:expand(s.source))
        self.watched[i] = {
            source = s.source,
            text = s.text,
            seen = info and (info.mtime .. ":" .. info.size) or nil,
            changed = false,
        }
    end
    self.on_change = on_change
    self.timer = self.mp.add_periodic_timer(self.interval, function()
        self:poll()
    end)
end

-- One polling step; the timer calls it, tests call it directly.
function M:poll()
    local watched = self.watched
    for i, w in pairs(watched or {}) do
        if self.watched ~= watched then
            return -- on_change re-watched or unwatched
        end
        local info = self.utils.file_info(self:expand(w.source))
        if info then -- a missing file (mid atomic save) is skipped for this poll
            local pair = info.mtime .. ":" .. info.size
            if pair ~= w.seen then
                w.seen, w.changed = pair, true
            elseif w.changed then
                w.changed = false
                local text = self:read(w.source)
                -- Empty is an editor mid-save (truncate, then write), never a shader to load: the
                -- write that follows changes mtime:size again and is read then.
                if text and text ~= "" and text ~= w.text then
                    w.text = text
                    self.on_change(i, text)
                end
            end
        end
    end
end

-- Records text as the last loaded text of watched entry i (after a forced reload).
function M:loaded(i, text)
    if self.watched and self.watched[i] then
        self.watched[i].text = text
    end
end

function M:unwatch()
    if self.timer then
        self.timer:kill()
        self.timer = nil
    end
    self.watched, self.on_change = nil, nil
end

function M:is_watching()
    return self.watched ~= nil
end

-- Deletes this session's copies, and other sessions' copies older than 24 hours.
function M:cleanup()
    for path in pairs(self.copies) do
        os.remove(path)
    end
    self.copies = {}
    local names = self.utils.readdir(self.dir, "files") or {}
    local now = self.now()
    for _, name in ipairs(names) do
        local session = name:match(COPY_PATTERN)
        if session then
            local path = join(self.dir, name)
            local info = self.utils.file_info(path)
            if session == self.session or (info and now - info.mtime > MAX_AGE) then
                os.remove(path)
            end
        end
    end
end

return M
