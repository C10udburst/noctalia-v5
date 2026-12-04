-- Noctalia minimap panel for DriftWM.
--
-- The map itself is a `ui.pixelStream`: a companion process
-- (scripts/minimap_stream.py) paints RGBA frames and Noctalia shows them live,
-- so the panel never touches SVG or the shell's image cache. Pointer positions
-- come back normalised to the frame, and the companion publishes the world
-- transform it is drawing with in view.json, which turns a click into canvas
-- coordinates and a plain `driftwm msg camera X Y`.

local theme = require("./theme.luau")
local driftwm = require("./driftwm.luau")

-- Map box in logical px, and the frame the companion paints for it. Painting at
-- 2x keeps icons crisp on a scaled output, and matching aspect ratios mean a
-- pointer position maps linearly with no letterbox maths.
local MAP_W = 580
local MAP_H = 420
local FRAME_W = MAP_W * 2
local FRAME_H = MAP_H * 2
local ICON_PX = 96

local DATA_DIR = noctalia.pluginDataDir() or (noctalia.pluginDir() .. "/data")
local SCRIPT = noctalia.pluginDir() .. "/scripts/minimap_stream.py"
local SOCK = DATA_DIR .. "/minimap.sock"
local PALETTE = DATA_DIR .. "/palette.json"
local INPUT = DATA_DIR .. "/input.json"
local ICONS = DATA_DIR .. "/icons.json"
local VIEW = DATA_DIR .. "/view.json"
local PIDFILE = DATA_DIR .. "/minimap.pid"
local HEARTBEAT = DATA_DIR .. "/minimap.alive"

local refresh  -- forward declared: the toolbar's restart handler closes over it

local state = {
    open = false,
    companionUp = false,
    lastSpawn = 0,
    alive = false,
    zoom = 1.0,
    camX = 0,
    camY = 0,
    windows = {},
    bookmarks = {},
    view = { left = -1000, right = 1000, top = 600, bottom = -600 },
    viewRev = -1,
    signature = "",
    iconCache = {},
    iconsDirty = false,
    drag = nil,
    hover = nil,
    paletteJson = "",
}

-- ── companion plumbing ──────────────────────────────────────────────────────

local function writeFileAtomic(path, text)
    local tmp = path .. ".tmp"
    if noctalia.writeFile(tmp, text) then
        noctalia.renameFile(tmp, path)
    end
end

-- The companion re-reads this file by mtime, so pushing the live palette every
-- time the theme changes repaints the map without a restart.
local function writePaletteIfNeeded()
    local colors = theme.getColors()
    local encoded = noctalia.json.encode({
        primary = colors.primary,
        on_surface = colors.onSurface,
        on_surface_variant = colors.onSurfaceVariant,
        surface = colors.surface,
        surface_container = colors.surfaceContainer,
        surface_variant = colors.surfaceVariant,
        secondary = colors.secondary,
        outline = colors.outline,
    })
    if encoded == state.paletteJson then return end
    state.paletteJson = encoded
    writeFileAtomic(PALETTE, encoded)
end

local function writeInput()
    local payload = {
        frame = { FRAME_W, FRAME_H },
        dragging = state.drag and true or false,
        hover = state.hover,
    }
    writeFileAtomic(INPUT, noctalia.json.encode(payload))
end

local function writeIcons()
    local map = {}
    for appId, path in pairs(state.iconCache) do
        if path then map[appId] = path end
    end
    writeFileAtomic(ICONS, noctalia.json.encode(map))
end

local function companionPid()
    local raw = noctalia.readFile(PIDFILE)
    if not raw then return nil end
    return tonumber(noctalia.string.trim(raw))
end

local function companionRunning()
    local info = noctalia.fileInfo(HEARTBEAT)
    if not info then return false end
    local age = noctalia.nowMs() / 1000 - info.mtime
    return age < 4 and companionPid() ~= nil
end

local function startCompanion()
    writePaletteIfNeeded()
    writeInput()
    writeIcons()
    -- No stale-process sweep: a companion from a dead session notices it lost
    -- every client and retires itself, and it will not unlink a socket it no
    -- longer owns. `pkill -f` is deliberately avoided - the pattern also matches
    -- whatever command line spawned it.
    local ok = noctalia.runAsync({
        "python3", SCRIPT,
        "--socket", SOCK,
        "--width", tostring(FRAME_W),
        "--height", tostring(FRAME_H),
        "--palette", PALETTE,
        "--input", INPUT,
        "--icons", ICONS,
        "--view-out", VIEW,
        "--pidfile", PIDFILE,
        "--heartbeat", HEARTBEAT,
    })
    state.lastSpawn = noctalia.nowMs()
    state.companionUp = ok and true or false
    if not ok then
        noctalia.log("driftwm minimap: could not start python3 " .. SCRIPT)
    end
    return ok
end

local function stopCompanion()
    local pid = companionPid()
    if pid then
        noctalia.runAsync({ "kill", "-TERM", tostring(pid) })
    end
    state.companionUp = false
end

local function ensureCompanion()
    if companionRunning() then
        state.companionUp = true
        return true
    end
    if noctalia.nowMs() - state.lastSpawn < 3000 then
        return false
    end
    return startCompanion()
end

-- ── compositor state published by the companion ─────────────────────────────

local function readView()
    local raw = noctalia.readFile(VIEW)
    if not raw or raw == "" then return false end
    local data = noctalia.json.decode(raw)
    if type(data) ~= "table" then return false end

    local view = data.view
    if type(view) ~= "table" then return false end
    state.view.left = tonumber(view.left) or state.view.left
    state.view.right = tonumber(view.right) or state.view.right
    state.view.top = tonumber(view.top) or state.view.top
    state.view.bottom = tonumber(view.bottom) or state.view.bottom
    state.viewRev = tonumber(view.rev) or state.viewRev

    local camera = data.camera
    if type(camera) == "table" then
        state.camX = tonumber(camera[1]) or state.camX
        state.camY = tonumber(camera[2]) or state.camY
    end
    state.zoom = tonumber(data.zoom) or state.zoom
    state.alive = data.alive == true
    state.windows = (type(data.windows) == "table") and data.windows or {}
    state.bookmarks = (type(data.bookmarks) == "table") and data.bookmarks or {}
    return true
end

-- Resolve icons a few at a time: appIconPath scans the filesystem on a miss and
-- the companion decodes them, so neither should run inside one tick.
local function resolveIcons()
    local pending = 0
    for _, w in ipairs(state.windows) do
        local appId = w.app_id
        if appId and appId ~= "" and state.iconCache[appId] == nil then
            local path = noctalia.appIconPath(appId, ICON_PX)
            state.iconCache[appId] = path or false
            state.iconsDirty = true
            pending = pending + 1
            if pending >= 4 then break end
        end
    end
    if state.iconsDirty then
        state.iconsDirty = false
        writeIcons()
    end
end

local function signature()
    local parts = {
        string.format("%d,%d", math.floor(state.camX), math.floor(state.camY)),
        string.format("%.3f", state.zoom),
        tostring(state.alive),
        tostring(#state.windows),
        tostring(state.viewRev),
    }
    for _, w in ipairs(state.windows) do
        table.insert(parts, string.format("%s:%s:%d,%d:%dx%d:%s:%s",
            tostring(w.id), tostring(w.app_id), w.x or 0, w.y or 0, w.w or 0, w.h or 0,
            tostring(w.focused), tostring(w.suspended)))
    end
    for name in pairs(state.bookmarks) do
        table.insert(parts, "b:" .. tostring(name))
    end
    return table.concat(parts, "|")
end

-- ── actions ─────────────────────────────────────────────────────────────────

local function goTo(x, y)
    driftwm.execCamera(x, y)
end

local function focusWindow(id, appId)
    if id and id > 0 then
        noctalia.runAsync({ "driftwm", "msg", "focus", "--id", tostring(math.floor(id)) })
    elseif appId and appId ~= "" then
        noctalia.runAsync({ "driftwm", "msg", "focus", tostring(appId) })
    end
end

-- World point under a normalised frame position (0,0 is the frame's top-left and
-- DriftWM's canvas Y points up).
local function canvasAt(nx, ny, view)
    local box = view or state.view
    local spanX = box.right - box.left
    local spanY = box.top - box.bottom
    if spanX <= 0 or spanY <= 0 then return nil end
    return box.left + nx * spanX, box.top - ny * spanY
end

function onMapDown(nx, ny)
    readView()
    state.drag = {
        nx = tonumber(nx) or 0,
        ny = tonumber(ny) or 0,
        camX = state.camX,
        camY = state.camY,
        view = {
            left = state.view.left, right = state.view.right,
            top = state.view.top, bottom = state.view.bottom,
        },
    }
    writeInput()
end

function onMapMove(nx, ny)
    state.hover = { tonumber(nx) or 0, tonumber(ny) or 0 }
    writeInput()
end

function onMapUp(nx, ny)
    local drag = state.drag
    state.drag = nil
    writeInput()
    if not drag then return end
    -- Without a live companion the transform in view.json is a leftover, and a
    -- click would move the camera somewhere the map is no longer showing.
    if not companionRunning() then return end

    local px = tonumber(nx) or drag.nx
    local py = tonumber(ny) or drag.ny
    if math.abs(px - drag.nx) < 0.015 and math.abs(py - drag.ny) < 0.015 then
        -- A tap: aim with the transform as it is right now.
        readView()
        local wx, wy = canvasAt(px, py)
        if wx then goTo(wx, wy) end
        return
    end

    -- A drag: grab the canvas, so the camera moves opposite to the pointer.
    local box = drag.view
    local dx = (px - drag.nx) * (box.right - box.left)
    local dy = (py - drag.ny) * (box.top - box.bottom)
    goTo(drag.camX - dx, drag.camY + dy)
end

function onMapCancel()
    state.drag = nil
    writeInput()
end

function onMapRightClick()
    driftwm.execAction("zoom-to-fit")
end

function onMapMiddleClick()
    driftwm.execAction("zoom-reset")
end

function onMapScroll(dx, dy)
    local steps = tonumber(dy) or 0
    if steps == 0 then steps = tonumber(dx) or 0 end
    if steps < 0 then
        driftwm.execAction("zoom-in")
    elseif steps > 0 then
        driftwm.execAction("zoom-out")
    end
end

function onOriginClick()
    goTo(0, 0)
end

function onRestartClick()
    stopCompanion()
    state.lastSpawn = 0
    ensureCompanion()
    refresh(true)
end

-- ── UI ──────────────────────────────────────────────────────────────────────

local function toolButton(label, glyphName, handler, tip)
    return ui.button({
        text = label,
        glyph = glyphName,
        glyphSize = 14,
        fontSize = 11,
        variant = "ghost",
        controlSize = "sm",
        tooltip = tip,
        onClick = handler,
    })
end

local function headerRow()
    return ui.row({ align = "center", justify = "space_between" }, {
        ui.row({ gap = 8, align = "center" }, {
            ui.glyph({ name = "map", size = 18, color = "primary" }),
            ui.label({ text = "DriftWM", fontSize = 15, fontWeight = "bold", color = "on_surface" }),
        }),
        ui.row({ gap = 8, align = "center" }, {
            ui.label({
                text = string.format("%.2fx", state.zoom),
                fontSize = 12, fontWeight = "bold", color = "primary",
            }),
            ui.label({
                text = string.format("(%d, %d)", math.floor(state.camX), math.floor(state.camY)),
                fontSize = 12, color = "on_surface_variant",
            }),
            ui.glyph({
                name = state.alive and "wifi" or "wifi-off",
                size = 15,
                color = state.alive and "on_surface_variant" or "error",
            }),
        }),
    })
end

local function toolbarRow()
    return ui.row({ gap = 4, align = "center", justify = "space_between" }, {
        ui.row({ gap = 2, align = "center" }, {
            toolButton("", "minus", function() driftwm.execAction("zoom-out") end, "Zoom out"),
            toolButton("1.0x", "zoom", function() driftwm.execAction("zoom-reset") end, "Zoom to 1.0"),
            toolButton("", "plus", function() driftwm.execAction("zoom-in") end, "Zoom in"),
            toolButton("Fit", "zoom-scan", function() driftwm.execAction("zoom-to-fit") end, "Zoom to fit every window"),
            toolButton("(0,0)", "target", onOriginClick, "Jump to the canvas origin"),
        }),
        toolButton("", "refresh", onRestartClick, "Restart the map stream"),
    })
end

local function mapColumn()
    local hint = "click to jump · drag to pan · scroll to zoom · right-click fits"
    if not state.companionUp then
        hint = "starting the map stream (needs python3)…"
    elseif not state.alive then
        hint = "driftwm is not answering - waiting for state"
    end
    return ui.column({ width = MAP_W, gap = 6 }, {
        ui.pixelStream({
            key = "map",
            path = SOCK,
            width = MAP_W,
            height = MAP_H,
            radius = 10,
            onPointerDown = onMapDown,
            onPointerMove = onMapMove,
            onPointerUp = onMapUp,
            onPointerCancel = onMapCancel,
            onRightClick = onMapRightClick,
            onMiddleClick = onMapMiddleClick,
            onScroll = onMapScroll,
        }),
        ui.label({ text = hint, fontSize = 10, color = "on_surface_variant" }),
    })
end

local function bookmarkRows()
    local names = {}
    for name in pairs(state.bookmarks) do
        table.insert(names, tostring(name))
    end
    if #names == 0 then return nil end
    table.sort(names)

    local chips = {}
    for index, name in ipairs(names) do
        if index <= 10 then
            local position = state.bookmarks[name]
            table.insert(chips, ui.button({
                key = "bm-" .. name,
                text = name,
                glyph = "bookmark",
                glyphSize = 12,
                fontSize = 11,
                variant = "outline",
                controlSize = "sm",
                tooltip = position and string.format("(%d, %d)",
                    math.floor(tonumber(position[1]) or 0),
                    math.floor(tonumber(position[2]) or 0)) or name,
                onClick = function()
                    if position then
                        goTo(tonumber(position[1]) or 0, tonumber(position[2]) or 0)
                    end
                end,
            }))
        end
    end
    return ui.column({ gap = 4 }, {
        ui.label({ text = "BOOKMARKS", fontSize = 10, fontWeight = "bold", color = "on_surface_variant" }),
        ui.row({ gap = 4, align = "center" }, chips),
    })
end

local function windowRows()
    local rows = {}
    for _, w in ipairs(state.windows) do
        local title = (w.title and w.title ~= "") and w.title or ""
        local appId = tostring(w.app_id or "")
        local tooltip = appId
        if title ~= "" then tooltip = tooltip .. "\n" .. title end
        tooltip = string.format("%s\n(%d, %d) %dx%d", tooltip, w.x or 0, w.y or 0, w.w or 0, w.h or 0)
        if w.suspended then tooltip = tooltip .. "\nsuspended" end
        table.insert(rows, ui.button({
            key = "win-" .. tostring(w.id),
            text = (title ~= "") and title or appId,
            glyph = w.focused and "circle-filled" or "circle",
            glyphSize = 12,
            fontSize = 11,
            variant = w.focused and "primary" or "ghost",
            controlSize = "sm",
            tooltip = tooltip,
            onClick = function() focusWindow(tonumber(w.id), appId) end,
        }))
        if #rows >= 40 then break end
    end
    if #rows == 0 then
        table.insert(rows, ui.label({
            text = "no windows on the canvas",
            fontSize = 11, color = "on_surface_variant",
        }))
    end
    return rows
end

local function sideColumn()
    local children = {}
    local bookmarks = bookmarkRows()
    if bookmarks then
        table.insert(children, bookmarks)
    end
    table.insert(children, ui.label({
        text = string.format("WINDOWS (%d)", #state.windows),
        fontSize = 10, fontWeight = "bold", color = "on_surface_variant",
    }))
    table.insert(children, ui.scroll({ flexGrow = 1, gap = 2, stickToBottom = false }, windowRows()))
    return ui.column({ flexGrow = 1, gap = 8 }, children)
end

local function buildTree()
    return ui.column({ gap = 8, padding = 12 }, {
        headerRow(),
        toolbarRow(),
        ui.row({ gap = 8, align = "start", flexGrow = 1 }, {
            mapColumn(),
            sideColumn(),
        }),
    })
end

function refresh(force)
    writePaletteIfNeeded()
    readView()
    resolveIcons()
    local nextSignature = signature()
    if force or nextSignature ~= state.signature then
        state.signature = nextSignature
        panel.render(buildTree())
    end
end

function onOpen()
    state.open = true
    noctalia.setUpdateInterval(120)
    startCompanion()
    refresh(true)
end

function onConfigChanged()
    writePaletteIfNeeded()
    refresh(true)
end

function onClose()
    state.open = false
    state.drag = nil
    state.hover = nil
    writeInput()
    stopCompanion()
end

function onExit()
    state.drag = nil
    state.hover = nil
    stopCompanion()
end

function update()
    if not state.open then return end
    ensureCompanion()
    refresh(false)
end
