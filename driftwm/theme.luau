local M = {}

-- Palette roles used by the panel and handed to the map companion as JSON, so
-- the painted frames follow the shell theme instead of a fixed colour set.
function M.getColors()
    return {
        primary = noctalia.getColor("primary") or "#36a166",
        surface = noctalia.getColor("surface") or "#22221b",
        surfaceContainer = noctalia.getColor("surface_container") or "#2b2a23",
        surfaceVariant = noctalia.getColor("surface_variant") or "#302f27",
        onSurface = noctalia.getColor("on_surface") or "#929181",
        onSurfaceVariant = noctalia.getColor("on_surface_variant") or "#929181",
        secondary = noctalia.getColor("secondary") or "#9cbf8f",
        outline = noctalia.getColor("outline_variant") or "#5c5b50",
    }
end

return M
