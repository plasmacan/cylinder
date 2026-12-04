// What the chat and admin pages share: UnoCSS's settings, and api(), which calls the chat room's API.

// Alpine reads every global as it starts, and Chrome warns as it reads this one, which is deprecated.
delete window.fence;

// The nonce of the page's Content-Security-Policy, which this script tag carries for UnoCSS's styles.
const nonce = document.currentScript.nonce;

// UnoCSS makes the page's CSS from Tailwind's classes as it runs. The CSP blocks every style element
// but the first one that it adds, which inject() gives the nonce, so all its CSS goes in that one: the
// presets' reset in the cascade layer "reset", the shortcuts in "parts", and the utilities after them.
function oneLayer(preset) {
    for (const preflight of preset.preflights ?? []) {
        const getCSS = preflight.getCSS;
        preflight.layer = "default";
        preflight.getCSS = async (context) => {
            const css = await getCSS(context);
            return css && `@layer reset {${css}}`;
        };
    }
    return preset;
}

// Icons from Lucide (lucide-1.83.0.LICENSE): only the ones that the pages use.
function lucide(inside) {
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
        `stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${inside}</svg>`
    );
}

const icons = {
    ban: lucide('<circle cx="12" cy="12" r="10"/><path d="M4.929 4.929 19.07 19.071"/>'),
    bell: lucide(
        '<path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M3.262 15.326A1 1 0 0 0 4 17h16a1 1 0 0 0 ' +
            '.74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326"/>'
    ),
    "bell-off": lucide(
        '<path d="M10.268 21a2 2 0 0 0 3.464 0"/><path d="M17 17H4a1 1 0 0 1-.74-1.673C4.59 13.956 6 12.499 ' +
            '6 8a6 6 0 0 1 .258-1.742"/><path d="m2 2 20 20"/><path d="M8.668 3.01A6 6 0 0 1 18 8c0 2.687.77 ' +
            '4.653 1.707 6.05"/>'
    ),
    "log-out": lucide(
        '<path d="m16 17 5-5-5-5"/><path d="M21 12H9"/><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>'
    ),
    "message-circle": lucide(
        '<path d="M2.992 16.342a2 2 0 0 1 .094 1.167l-1.065 3.29a1 1 0 0 0 1.236 1.168l3.413-.998a2 2 0 0 1 ' +
            '1.099.092 10 10 0 1 0-4.777-4.719"/>'
    ),
    send: lucide(
        '<path d="M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-' +
            '.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z"/><path d="m21.854 2.147-10.94 10.939"/>'
    ),
    shield: lucide(
        '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 ' +
            '4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>'
    ),
    x: lucide('<path d="M18 6 6 18"/><path d="m6 6 12 12"/>'),
};

// What more than one place has, under one name. A utility on the same element wins over them.
const shortcuts = {
    field: "w-full rounded-xl border border-line bg-card px-3 py-2.5 text-base text-text",
    button:
        "inline-flex items-center justify-center gap-2 rounded-xl bg-accent px-4 py-2.5 font-semibold " +
        "text-card disabled:opacity-50 media-hover:hover:brightness-110",
    "button-quiet":
        "inline-flex items-center gap-1.5 rounded-lg border border-line bg-card px-3 py-1.5 text-sm " +
        "font-medium text-text media-hover:hover:bg-page",
    card: "flex flex-col gap-3 rounded-2xl border border-line bg-card p-4 shadow-sm",
    note: "text-sm text-muted",
    problem: "text-sm text-danger",
};

const colors = ["page", "card", "text", "muted", "line", "accent", "danger", "good", "warn"];

window.__unocss = {
    presets: [
        // functions, since the presets' scripts run after this one
        () => oneLayer(window.__unocss_runtime.presets.presetWind4({ dark: "media" })),
        () => window.__unocss_runtime.presets.presetIcons({ collections: { lucide: icons } }),
    ],
    postprocess: [
        (util) => {
            util.layer = "default";
            const name = util.selector.match(/^\.([\w-]+)/)?.[1];
            if (Object.hasOwn(shortcuts, name)) {
                util.parent = ["@layer parts", util.parent].filter(Boolean).join(" $$ ");
            }
        },
    ],
    theme: {
        colors: Object.fromEntries(colors.map((name) => [name, `var(--${name})`])),
        // hover only where there is a pointer: on a touch screen, a tap would leave it on
        media: { hover: "(hover: hover)" },
    },
    shortcuts,
    runtime: {
        inject(style) {
            style.nonce = nonce;
            document.head.append(style);
        },
    },
};

// Call the API, with body as JSON if there is one. Return the JSON of the answer, or null for none.
// An error throws, with the message that the API gave.
async function api(path, { method = "GET", body } = {}) {
    const headers = body === undefined ? {} : { "Content-Type": "application/json" };
    const response = await fetch(path, { method, headers, body: JSON.stringify(body) });
    if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw Object.assign(new Error(error), { status: response.status });
    }
    return response.status === 204 ? null : response.json();
}

// "3:04 PM", in the reader's own time and language
function clock(at) {
    return new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}
