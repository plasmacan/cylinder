// The chat page: the messages, as the server streams them, and a box to say something. While you are
// away from the tab, a message from someone else chimes, and the tab's title and icon blink until you
// come back.
document.addEventListener("alpine:init", () => {
    Alpine.data("chat", () => ({
        username: localStorage.getItem("username") ?? "",
        text: "",
        messages: [],
        live: false,
        sending: false,
        problem: "",
        sound: localStorage.getItem("sound") !== "off",
        unread: 0,
        lit: false,
        title: document.title,

        init() {
            const source = new EventSource("/api/chat/events");
            source.onopen = () => {
                this.live = true;
            };
            source.onmessage = (event) => this.add(JSON.parse(event.data));
            source.onerror = () => {
                this.live = false;
                // EventSource tries again by itself, unless the server refused it
                if (source.readyState === EventSource.CLOSED) this.problem = "This address is banned.";
            };
            document.addEventListener("visibilitychange", () => this.seen());
            window.addEventListener("focus", () => this.seen());
            setInterval(() => this.blink(), 1000);
            this.focusOnceShown();
        },

        get status() {
            return this.live ? "Live" : "Connecting…";
        },

        get dot() {
            return this.live ? "bg-good" : "bg-warn";
        },

        get soundIcon() {
            return this.sound ? "i-lucide-bell" : "i-lucide-bell-off";
        },

        get soundLabel() {
            return this.sound ? "Turn the sound off" : "Turn the sound on";
        },

        // The page is hidden until UnoCSS has made its CSS, and a hidden field cannot take the focus.
        focusOnceShown() {
            const field = this.username ? this.$refs.text : this.$refs.name;
            if (!document.body.hasAttribute("un-cloak")) return field.focus();
            const shown = new MutationObserver(() => {
                shown.disconnect();
                field.focus();
            });
            shown.observe(document.body, { attributes: true, attributeFilter: ["un-cloak"] });
        },

        add(message) {
            const mine = message.username.toLowerCase() === this.username.toLowerCase();
            message.time = clock(message.at);
            message.initial = message.username[0].toUpperCase();
            message.row = mine ? "flex-row-reverse" : "";
            message.side = mine ? "items-end" : "items-start";
            message.bubble = mine
                ? "rounded-br-md bg-accent text-card"
                : "rounded-bl-md border border-line bg-card";
            this.messages.push(message);
            this.$nextTick(() => this.$refs.end.scrollIntoView({ block: "end" }));
            if (!mine && (document.hidden || !document.hasFocus())) {
                this.unread += 1;
                if (this.sound) chime();
            }
        },

        seen() {
            if (document.hidden || !document.hasFocus()) return;
            this.unread = 0;
            this.blink();
        },

        // Every second while there are unread messages: the title and the icon switch between the
        // number that came and the page's own.
        blink() {
            this.lit = this.unread > 0 && !this.lit;
            const plural = this.unread === 1 ? "" : "s";
            const count = this.unread ? `(${this.unread}) ` : "";
            document.title = this.lit ? `${this.unread} new message${plural}` : count + this.title;
            const icon = this.lit ? "/static/favicon-unread.svg" : "/static/favicon.svg";
            document.querySelector('link[rel="icon"]').href = icon;
        },

        toggleSound() {
            this.sound = !this.sound;
            localStorage.setItem("sound", this.sound ? "on" : "off");
        },

        async send() {
            this.problem = "";
            this.sending = true;
            try {
                const body = { username: this.username, text: this.text };
                await api("/api/chat/messages", { method: "POST", body });
                localStorage.setItem("username", this.username);
                this.text = "";
            } catch (error) {
                this.problem = error.message;
            } finally {
                this.sending = false;
            }
        },
    }));
});

// Two short notes, made in the page, so that there is no sound file to fetch. A browser lets a page
// play sound only once it has been clicked or typed in.
function chime() {
    if (!navigator.userActivation?.hasBeenActive) return;
    const audio = new AudioContext();
    const tone = audio.createOscillator();
    const volume = audio.createGain();
    const now = audio.currentTime;
    tone.frequency.setValueAtTime(880, now);
    tone.frequency.setValueAtTime(1320, now + 0.12);
    volume.gain.setValueAtTime(0.15, now);
    volume.gain.exponentialRampToValueAtTime(0.001, now + 0.5);
    tone.connect(volume).connect(audio.destination);
    tone.onended = () => audio.close();
    tone.start(now);
    tone.stop(now + 0.5);
}
