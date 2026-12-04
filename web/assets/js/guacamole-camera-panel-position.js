export function createCameraPanelPosition(panel) {
    let collapsedPosition = null;

    return {
        rememberCollapsed() {
            const rectangle = panel.getBoundingClientRect();
            collapsedPosition = { left: rectangle.left, top: rectangle.top };
        },
        restoreCollapsed() {
            if (!collapsedPosition) return false;
            panel.style.left = `${collapsedPosition.left}px`;
            panel.style.top = `${collapsedPosition.top}px`;
            panel.style.right = 'auto';
            return true;
        },
    };
}
