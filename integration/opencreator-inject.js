(() => {
    'use strict';

    const DASHBOARD_URL = `${window.location.protocol}//${window.location.hostname}:8765/`;
    const ROOT_ID = 'opencreator-integration';

    function initialize() {
        const existingRoot = document.getElementById(ROOT_ID);
        const existingHost = document.getElementById('opencreator-frame-host');

        if (existingRoot && existingHost) return true;

        existingRoot?.remove();
        existingHost?.remove();

        let toolbar;
        let main;
        let wrapper;
        let original;

        if (document.querySelector('#page-container')) {
            toolbar = document.querySelector('header.topbar .v-toolbar__content');
            main = document.querySelector('#content.v-main');
            wrapper = document.querySelector('#content .v-main__wrap');
            original = document.querySelector('#page-container');
        } else {
            main = document.querySelector('main.v-main');
            wrapper = main?.querySelector('.v-main__wrap');
            original = wrapper?.querySelector(':scope > .container');
            toolbar = document.querySelector('.v-app-bar .v-toolbar__content');
        }

        if (!toolbar || !main || !wrapper || !original) return false;

        const root = document.createElement('div');
        root.id = ROOT_ID;

        const style = document.getElementById(`${ROOT_ID}-style`)
            || document.createElement('style');
        style.id = `${ROOT_ID}-style`;
        style.textContent = `
            #${ROOT_ID} {
                display: inline-flex;
                align-items: center;
                flex: none;
                margin: 0 12px 0 0;
                z-index: 20;
            }
            #${ROOT_ID} button {
                box-sizing: border-box;
                min-width: 150px;
                border: 1px solid currentColor;
                border-radius: 6px;
                padding: 6px 12px;
                color: inherit;
                background: rgba(128,128,128,.18);
                font: 500 14px/1.4 Roboto, system-ui, sans-serif;
                white-space: nowrap;
                cursor: pointer;
            }
            #${ROOT_ID} button:hover {
                background: rgba(128,128,128,.4);
            }
            #${ROOT_ID} button:active {
                transform: translateY(1px);
            }
            header.topbar #${ROOT_ID} {
                margin-left: 10px;
            }
            @media (max-width: 599px) {
                #${ROOT_ID} { margin-right: 6px; }
                #${ROOT_ID} button { min-width: 116px; padding: 5px 6px; font-size: 12px; }
            }
            #opencreator-frame-host {
                display: none;
                position: absolute;
                inset: 0;
                z-index: 5;
                min-height: calc(100vh - 84px);
                background: #121212;
            }
            #opencreator-frame-host iframe {
                display: block;
                width: 100%;
                height: 100%;
                min-height: calc(100vh - 84px);
                border: 0;
            }
        `;
        document.head.appendChild(style);

        const openButton = document.createElement('button');
        openButton.type = 'button';
        openButton.textContent = 'SBC Mode Monitor';

        const printerButton = document.createElement('button');
        printerButton.type = 'button';
        printerButton.textContent = 'Printer';
        printerButton.style.display = 'none';

        root.append(openButton, printerButton);
        // Before the name of the printer, after the logo; at the end of the bar if there is no name
        const title = toolbar.querySelector('.v-toolbar__title');
        if (title) title.before(root); else toolbar.appendChild(root);

        const host = document.createElement('div');
        host.id = 'opencreator-frame-host';

        const iframe = document.createElement('iframe');
        iframe.src = DASHBOARD_URL;
        iframe.title = 'OpenCreator Dashboard';

        host.appendChild(iframe);
        wrapper.appendChild(host);

        const originalDisplay = original.style.display;
        wrapper.style.position = 'relative';

        function showDashboard(show) {
            original.style.display = show ? 'none' : originalDisplay;
            host.style.display = show ? 'block' : 'none';

            openButton.style.display = show ? 'none' : '';
            printerButton.style.display = show ? '' : 'none';

            openButton.classList.toggle('active', show);
            openButton.setAttribute('aria-pressed', String(show));
        }

        openButton.addEventListener('click', () => {
            // Reload only the dashboard (like F5), so data is never stale.
            iframe.src = DASHBOARD_URL;
            showDashboard(true);
        });
        printerButton.addEventListener('click', () => showDashboard(false));

        console.info('[OpenCreator] Integration initialized');
        return true;
    }

    initialize();

    const observer = new MutationObserver(() => {
        const root = document.getElementById(ROOT_ID);
        const host = document.getElementById('opencreator-frame-host');

        if (!root || !host) initialize();
    });

    observer.observe(document.documentElement, {
        childList: true,
        subtree: true
    });
})();
