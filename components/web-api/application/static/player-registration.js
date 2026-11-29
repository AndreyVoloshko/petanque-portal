(() => {
    const country = document.getElementById('id_country');
    const patronymic = document.getElementById('patronymic-field-group');
    const patronymicInput = document.getElementById('id_patronymic');
    const account = document.getElementById('account-access-field-group');

    function syncCountryFields(showErrors = false) {
        patronymic.hidden = Boolean(country.value && country.value !== 'UA');
        patronymicInput.disabled = patronymic.hidden;
        account.hidden = country.value !== 'UA' && !(showErrors && account.querySelector('[aria-invalid="true"]'));
        account.disabled = account.hidden;
    }

    syncCountryFields(true);
    country.addEventListener('change', () => syncCountryFields());

    const form = document.getElementById('player-registration-form');
    const tokenInput = document.getElementById('id_autocaptcha_token');
    const submitButton = form.querySelector('[type="submit"]');

    if (form.dataset.autocaptchaKey) {
        form.addEventListener('submit', event => {
            event.preventDefault();
            if (submitButton.disabled) return;
            submitButton.disabled = true;
            tokenInput.value = '';
            const submit = () => HTMLFormElement.prototype.submit.call(form);
            if (typeof grecaptcha === 'undefined') {
                submit();
                return;
            }
            grecaptcha.ready(() => {
                grecaptcha.execute(form.dataset.autocaptchaKey, {action: form.dataset.autocaptchaAction})
                    .then(token => { tokenInput.value = token; })
                    .then(submit, submit);
            });
        });
    }
})();
