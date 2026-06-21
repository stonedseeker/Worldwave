// Worldwave client. Owns the WebSocket, screen state, and the dev signal test.
// Session {code, playerId, nickname} is stashed in localStorage so a reload
// reconnects straight over WS without re-joining.

document.addEventListener('alpine:init', () => {
  Alpine.data('worldwave', () => ({
    screen: 'join',
    connected: false,
    nickname: '',
    codeInput: '',
    error: '',
    info: '',
    origin: location.host,

    playerId: null,
    room: { code: '', host_id: '', players: [] },

    // dev signal test
    nowPlaying: false,
    signalLoading: false,
    streamUrl: '',
    devAnswer: {},

    ws: null,

    get isHost() { return this.playerId && this.playerId === this.room.host_id; },

    init() {
      const saved = this.load();
      if (saved) {
        this.nickname = saved.nickname || '';
        this.playerId = saved.playerId;
        this.room.code = saved.code;
        this.connect(saved.code, saved.playerId);  // reconnect, no REST
      }
    },

    // ---- REST setup ----
    async create() {
      if (!this.nickname.trim()) return;
      this.error = '';
      const r = await fetch('/api/rooms', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ nickname: this.nickname.trim() }),
      });
      if (!r.ok) { this.error = 'Could not start a room.'; return; }
      const { room_code, player_id } = await r.json();
      this.enter(room_code, player_id);
    },

    async join() {
      if (!this.nickname.trim() || this.codeInput.length < 4) return;
      this.error = '';
      const r = await fetch(`/api/rooms/${this.codeInput}/join`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ nickname: this.nickname.trim() }),
      });
      if (r.status === 404) { this.error = 'No room with that code.'; return; }
      if (r.status === 409) { this.error = 'That game already started.'; return; }
      if (!r.ok) { this.error = 'Could not join.'; return; }
      const { room_code, player_id } = await r.json();
      this.enter(room_code, player_id);
    },

    enter(code, playerId) {
      this.playerId = playerId;
      this.room.code = code;
      this.save({ code, playerId, nickname: this.nickname.trim() });
      this.connect(code, playerId);
    },

    // ---- WebSocket ----
    connect(code, playerId) {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      this.ws = new WebSocket(`${proto}://${location.host}/ws/${code}/${playerId}`);

      this.ws.onopen = () => { this.connected = true; };
      this.ws.onmessage = (e) => this.onMessage(JSON.parse(e.data));
      this.ws.onclose = (e) => {
        this.connected = false;
        if (e.code === 4404) { this.clear(); return; }   // room/player gone
        setTimeout(() => { if (this.playerId) this.connect(this.room.code, this.playerId); }, 1500);
      };
    },

    onMessage(msg) {
      const p = msg.payload || {};
      switch (msg.type) {
        case 'ROOM_STATE':
          this.room = p;
          this.screen = 'lobby';
          break;
        case 'PLAYER_JOINED':
          if (!this.room.players.find(x => x.id === p.id)) this.room.players.push(p);
          else Object.assign(this.room.players.find(x => x.id === p.id), p);
          break;
        case 'PLAYER_LEFT': {
          const pl = this.room.players.find(x => x.id === p.id);
          if (pl) pl.connected = false;
          break;
        }
        case 'PREVIEW':
          this.streamUrl = `/stream/${p.stream_token}`;
          this.devAnswer = p.dev_answer || {};
          this.nowPlaying = true;
          this.signalLoading = false;
          break;
        case 'INFO': this.info = p.message; break;
        case 'ERROR': this.error = p.message; break;
      }
    },

    // ---- dev signal test ----
    async testSignal() {
      this.signalLoading = true;
      const r = await fetch(`/api/rooms/${this.room.code}/preview?player_id=${this.playerId}`, { method: 'POST' });
      if (!r.ok) {
        this.signalLoading = false;
        this.info = r.status === 503 ? 'No live station right now — try again.' : 'Could not tune in.';
      }
    },

    // ---- session persistence ----
    save(s) { try { localStorage.setItem('worldwave', JSON.stringify(s)); } catch {} },
    load() { try { return JSON.parse(localStorage.getItem('worldwave')); } catch { return null; } },
    clear() { try { localStorage.removeItem('worldwave'); } catch {} this.playerId = null; this.screen = 'join'; },
  }));
});
