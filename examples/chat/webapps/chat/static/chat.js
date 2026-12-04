// The chat page: the messages, as the server streams them, and a box to say something.
document.addEventListener("alpine:init", () => {
    Alpine.data("chat", () => ({
        username: localStorage.getItem("username") ?? "",
        text: "",
        messages: [],
        live: false,
        sending: false,
        problem: "",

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
        },

        get status() {
            return this.live ? "Live" : "Connecting…";
        },

        get dot() {
            return this.live ? "bg-good" : "bg-warn";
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
