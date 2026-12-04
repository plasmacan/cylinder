// The admin page: sign in, watch the messages with the address of each, and ban names and addresses.
document.addEventListener("alpine:init", () => {
    Alpine.data("admin", () => ({
        // both false until the server has said which, so that neither part of the page shows too soon
        signedIn: false,
        signedOut: false,
        password: "",
        newPassword: "",
        defaultPassword: false,
        messages: [],
        bans: [],
        kind: "username",
        value: "",
        problem: "",
        notice: "",
        source: null,

        init() {
            this.load();
        },

        async load() {
            const { admin } = await api("/api/session");
            this.signedIn = admin;
            this.signedOut = !admin;
            if (!admin) return;
            const state = await api("/api/admin");
            this.defaultPassword = state.default_password;
            this.bans = state.bans.map((ban) => ({
                ...ban,
                label: ban.kind === "ip" ? "IP" : "Name",
                unbanLabel: `Lift the ban on ${ban.value}`,
            }));
            if (!this.source) this.listen();
        },

        listen() {
            this.messages = [];
            this.source = new EventSource("/api/admin/events");
            this.source.onmessage = (event) => {
                const message = JSON.parse(event.data);
                message.time = clock(message.at);
                this.messages.unshift(message);
                this.messages.splice(100);
            };
            this.source.onerror = () => {
                // refused, as once the session has ended: show the sign-in form
                if (this.source.readyState === EventSource.CLOSED) this.stop().load();
            };
        },

        stop() {
            this.source?.close();
            this.source = null;
            return this;
        },

        // Make the calls of action, and show the error if one fails.
        async act(action) {
            this.problem = "";
            this.notice = "";
            try {
                await action();
            } catch (error) {
                this.problem = error.message;
            }
        },

        signIn() {
            return this.act(async () => {
                await api("/api/session", { method: "POST", body: { password: this.password } });
                this.password = "";
                await this.load();
            });
        },

        signOut() {
            return this.act(async () => {
                await api("/api/session", { method: "DELETE" });
                this.stop();
                this.signedIn = false;
                this.signedOut = true;
            });
        },

        changePassword() {
            return this.act(async () => {
                await api("/api/admin/password", { method: "PUT", body: { password: this.newPassword } });
                this.newPassword = "";
                this.notice = "The password has been changed.";
                await this.load();
            });
        },

        ban(kind, value) {
            return this.act(async () => {
                await api("/api/admin/bans", { method: "POST", body: { kind, value } });
                await this.load();
            });
        },

        banUsername(message) {
            return this.ban("username", message.username);
        },

        banIp(message) {
            return this.ban("ip", message.ip);
        },

        async addBan() {
            await this.ban(this.kind, this.value);
            if (!this.problem) this.value = "";
        },

        unban(ban) {
            return this.act(async () => {
                await api(`/api/admin/bans/${ban.id}`, { method: "DELETE" });
                await this.load();
            });
        },
    }));
});
