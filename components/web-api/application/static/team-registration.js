(() => {
    const form = document.querySelector('.registration-team-form');
    const $ = window.jQuery;
    if (!$?.fn.select2) {
        form.querySelector('[data-roster-search-unavailable]').hidden = false;
        return;
    }

    for (const field of form.querySelectorAll('.player-autocomplete')) {
        const fieldGroup = field.closest('.public-form-field');
        const label = field.labels[0];
        const $field = $(field);
        $field.select2({
            ajax: {url: form.dataset.searchUrl, dataType: 'json', delay: 250},
            allowClear: true,
            dropdownParent: $(fieldGroup),
            minimumInputLength: Number(field.dataset.minimumInputLength),
            placeholder: field.dataset.placeholder,
            width: '100%',
            language: {
                inputTooShort: () => form.dataset.searchShort,
                noResults: () => form.dataset.noResults,
                searching: () => form.dataset.searching,
                errorLoading: () => form.dataset.searchError,
            },
        });

        const selection = field.nextElementSibling.querySelector('.select2-selection');
        selection.setAttribute('aria-labelledby', label.id + ' ' + selection.getAttribute('aria-labelledby'));
        if (field.required) selection.setAttribute('aria-required', 'true');
        for (const attribute of ['aria-invalid', 'aria-describedby']) {
            if (field.hasAttribute(attribute)) selection.setAttribute(attribute, field.getAttribute(attribute));
        }

        $field.on('select2:open', () => {
            const input = fieldGroup.querySelector('.select2-container--open .select2-search__field');
            if (!input) return;

            // Select2 4.0 uses jQuery focus events, which don't always reach the search box.
            input.setAttribute('aria-labelledby', label.id);
            input.focus({preventScroll: true});

            requestAnimationFrame(() => {
                const dropdown = input.isConnected && input.closest('.select2-dropdown--below');
                if (!dropdown) return;

                // Keep the search in place when results arrive by letting the list scroll.
                const results = dropdown.querySelector('.select2-results__options');
                const listHeight = results.getBoundingClientRect().height;
                const spaceBelow = document.documentElement.clientHeight - dropdown.getBoundingClientRect().bottom;
                const maxHeight = Math.max(listHeight, Math.floor(listHeight + spaceBelow) - 1);
                fieldGroup.style.setProperty('--roster-results-max-height', `${maxHeight}px`);
            });
        });
        $field.on('select2:close', () => fieldGroup.style.removeProperty('--roster-results-max-height'));

        function focusSelection(event) {
            event.preventDefault();
            selection.focus();
        }

        label.addEventListener('click', focusSelection);
        for (const link of form.querySelectorAll('.public-form-errors a')) {
            if (link.hash === '#' + field.id) link.addEventListener('click', focusSelection);
        }
    }
})();
