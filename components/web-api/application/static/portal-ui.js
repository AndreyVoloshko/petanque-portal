(() => {
    'use strict';

    const portal = window.PetanquePortal = window.PetanquePortal || {};

    const TOOLTIP_SELECTOR = '[data-bs-toggle="tooltip"], [data-toggle="tooltip"]';
    const LINKED_ROW_SELECTOR = '#players tbody tr.players-row, #clubs tbody tr.clubs-row, .player-tournament-row';
    const ROW_CONTROL_SELECTOR = 'a, button, input, select, textarea, label, summary, [contenteditable]';
    let activeTooltipTrigger = null;
    let hoveredTooltipTrigger = null;

    function tooltipTrigger(node) {
        return node instanceof Element ? node.closest(TOOLTIP_SELECTOR) : null;
    }

    function hideTooltip() {
        if (!activeTooltipTrigger) return;

        window.bootstrap?.Tooltip.getInstance(activeTooltipTrigger)?.hide();
        activeTooltipTrigger = null;
    }

    function showTooltip(trigger) {
        if (trigger === activeTooltipTrigger) return;

        hideTooltip();
        const Tooltip = window.bootstrap?.Tooltip;
        if (!Tooltip) return;

        const tooltip = Tooltip.getOrCreateInstance(trigger, {
            container: 'body',
            offset: [0, 2],
            trigger: 'manual',
            // Keep show, hide, and disposal synchronous when replacing list rows.
            animation: false
        });
        tooltip.show();
        if (trigger.hasAttribute('aria-describedby')) activeTooltipTrigger = trigger;
    }

    function disposeTooltips(root) {
        if (root.contains(activeTooltipTrigger)) hideTooltip();
        if (root.contains(hoveredTooltipTrigger)) hoveredTooltipTrigger = null;

        for (const trigger of root.querySelectorAll(TOOLTIP_SELECTOR)) {
            window.bootstrap?.Tooltip.getInstance(trigger)?.dispose();
        }
    }

    document.addEventListener('pointerover', event => {
        if (event.pointerType === 'touch') return;

        const trigger = tooltipTrigger(event.target);
        if (!trigger || tooltipTrigger(event.relatedTarget) === trigger) return;

        hoveredTooltipTrigger = trigger;
        showTooltip(trigger);
    });

    document.addEventListener('pointerout', event => {
        const trigger = hoveredTooltipTrigger;
        if (event.pointerType === 'touch' || !trigger || !trigger.contains(event.target)
            || tooltipTrigger(event.relatedTarget) === trigger) return;

        hoveredTooltipTrigger = null;
        const focused = document.activeElement;
        const hasKeyboardFocus = trigger.contains(focused) && focused.matches(':focus-visible');
        if (trigger === activeTooltipTrigger && !hasKeyboardFocus) hideTooltip();
    });

    document.addEventListener('focusin', event => {
        const trigger = tooltipTrigger(event.target);
        if (trigger && event.target.matches(':focus-visible')) showTooltip(trigger);
    });

    document.addEventListener('focusout', event => {
        const trigger = activeTooltipTrigger;
        if (trigger && trigger !== hoveredTooltipTrigger && trigger.contains(event.target)
            && !trigger.contains(event.relatedTarget)) {
            hideTooltip();
        }
    });

    document.addEventListener('pointerup', event => {
        if (event.pointerType !== 'touch' || !(event.target instanceof Element)
            || event.target.closest('.tooltip')) return;

        const trigger = tooltipTrigger(event.target);
        if (!trigger || trigger === activeTooltipTrigger || trigger.closest('a[href]')) {
            hideTooltip();
        } else {
            showTooltip(trigger);
        }
    });

    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') hideTooltip();
    });

    document.addEventListener('hidden.bs.tooltip', event => {
        if (event.target === activeTooltipTrigger) activeTooltipTrigger = null;
    });

    document.addEventListener('click', event => {
        if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey
            || event.shiftKey || !(event.target instanceof Element)) return;
        if (event.target.closest(ROW_CONTROL_SELECTOR)) return;

        const href = event.target.closest(LINKED_ROW_SELECTOR)?.dataset.href;
        if (href) window.location.assign(href);
    });

    for (const card of document.querySelectorAll('[data-tournament-notes-card]')) {
        const editButton = card.querySelector('[data-tournament-notes-edit]');
        const display = card.querySelector('[data-tournament-notes-display]');
        const form = card.querySelector('[data-tournament-notes-form]');
        const textarea = form?.querySelector('textarea');
        if (!editButton || !display || !textarea) continue;

        editButton.addEventListener('click', () => {
            const editing = form.hidden;
            form.hidden = !editing;
            display.hidden = editing;
            editButton.setAttribute('aria-expanded', String(editing));

            if (editing) {
                textarea.focus();
                textarea.setSelectionRange(textarea.value.length, textarea.value.length);
            }
        });
    }

    portal.tooltips = { dispose: disposeTooltips };
})();
