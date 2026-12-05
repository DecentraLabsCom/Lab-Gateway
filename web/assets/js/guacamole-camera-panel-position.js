export function createCameraPanelPosition(panel) {
    let collapsedPosition = null;
    let expandedCorner = null;

    return {
        rememberCollapsed() {
            const rectangle = panel.getBoundingClientRect();
            collapsedPosition = { left: rectangle.left, top: rectangle.top };
            expandedCorner = null;
        },
        rememberExpandedCorner(viewportWidth, viewportHeight) {
            const rectangle = panel.getBoundingClientRect();
            const horizontal = rectangle.left + rectangle.width / 2 >= viewportWidth / 2 ? 'right' : 'left';
            const vertical = rectangle.top + rectangle.height / 2 >= viewportHeight / 2 ? 'bottom' : 'top';
            expandedCorner = {
                horizontal,
                vertical,
                x: horizontal === 'right' ? rectangle.right : rectangle.left,
                y: vertical === 'bottom' ? rectangle.bottom : rectangle.top,
            };
        },
        restoreCollapsed() {
            if (expandedCorner) {
                const rectangle = panel.getBoundingClientRect();
                panel.style.left = `${expandedCorner.horizontal === 'right' ? expandedCorner.x - rectangle.width : expandedCorner.x}px`;
                panel.style.top = `${expandedCorner.vertical === 'bottom' ? expandedCorner.y - rectangle.height : expandedCorner.y}px`;
                expandedCorner = null;
            } else if (collapsedPosition) {
                panel.style.left = `${collapsedPosition.left}px`;
                panel.style.top = `${collapsedPosition.top}px`;
            } else {
                return false;
            }
            panel.style.right = 'auto';
            return true;
        },
    };
}
