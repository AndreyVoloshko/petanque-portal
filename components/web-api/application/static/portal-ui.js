(function(window, document, $) {
    'use strict';

    var portal = window.PetanquePortal = window.PetanquePortal || {};

    var RESPONSIVE_QUERIES = {
        mobile: '(max-width: 767.98px)',
        tablet: '(min-width: 768px) and (max-width: 1400px)',
        compact: '(max-width: 1400px)'
    };
    var RESPONSIVE_PAGE_SIZES = {
        defaultValue: 50,
        tablet: 30,
        mobile: 25
    };
    const TOOLTIP_SELECTOR = '[data-bs-toggle="tooltip"], [data-toggle="tooltip"]';
    let activeTooltipTrigger = null;
    let hoveredTooltipTrigger = null;

    function mediaMatches(queryName) {
        if (!window.matchMedia || !RESPONSIVE_QUERIES[queryName]) {
            return false;
        }

        return window.matchMedia(RESPONSIVE_QUERIES[queryName]).matches;
    }

    function responsivePageSize() {
        if (mediaMatches('mobile')) {
            return RESPONSIVE_PAGE_SIZES.mobile;
        }

        if (mediaMatches('compact')) {
            return RESPONSIVE_PAGE_SIZES.tablet;
        }

        return RESPONSIVE_PAGE_SIZES.defaultValue;
    }

    function responsiveLayout() {
        if (mediaMatches('mobile')) {
            return 'mobile';
        }

        if (mediaMatches('tablet')) {
            return 'tablet';
        }

        return 'desktop';
    }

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

    function initRowClicks() {
        $(document).on('click', '#players tbody tr.players-row, #clubs tbody tr.clubs-row, .player-tournament-row', function(event) {
            var href;

            if ($(event.target).closest('a, button, input, select').length) {
                return;
            }

            href = $(this).data('href');
            if (href) {
                window.location.href = href;
            }
        });
    }

    function initTournamentNotesCards() {
        $('[data-tournament-notes-card]').each(function() {
            var $card = $(this);
            var $editButton = $card.find('[data-tournament-notes-edit]');
            var $display = $card.find('[data-tournament-notes-display]');
            var $form = $card.find('[data-tournament-notes-form]');
            var $textarea = $form.find('textarea');

            if ($card.data('notesInitialized') || !$editButton.length || !$display.length || !$form.length || !$textarea.length) {
                return;
            }

            $card.data('notesInitialized', true);
            $editButton.on('click', function() {
                var isEditing = !$form.prop('hidden');
                var textarea = $textarea[0];

                $form.prop('hidden', isEditing);
                $display.prop('hidden', !isEditing);
                $editButton.attr('aria-expanded', isEditing ? 'false' : 'true');

                if (!isEditing) {
                    textarea.focus();
                    textarea.setSelectionRange(textarea.value.length, textarea.value.length);
                }
            });
        });
    }

    function initPortalUi() {
        initRowClicks();
        initTournamentNotesCards();

        $(document).on('click', '.players-column-help', function(event) {
            event.preventDefault();
            event.stopPropagation();
        });

        $(document).on('click', '.force-follow-link', function(event) {
            event.preventDefault();
            window.location.href = $(this).attr('href');
        });
    }

    portal.responsive = {
        pageSize: responsivePageSize,
        layout: responsiveLayout
    };

    portal.tooltips = { dispose: disposeTooltips };

    if ($) $(initPortalUi);
})(window, document, window.jQuery);
