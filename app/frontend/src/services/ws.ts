export type WsHandler = (event: string, data: unknown) => void;

export class LiveWsClient {
  private ws: WebSocket | null = null;
  private handlers = new Set<WsHandler>();
  private reconnectTimer: number | null = null;
  private stopped = false;

  subscribe(fn: WsHandler): () => void {
    this.handlers.add(fn);
    return () => {
      this.handlers.delete(fn);
    };
  }

  connect() {
    this.stopped = false;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${proto}//${window.location.host}/ws`;
    const ws = new WebSocket(url);
    this.ws = ws;

    ws.onopen = () => {
      this.emit('_status', { connected: true });
    };

    ws.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(ev.data);
        if (parsed && parsed.event) {
          this.emit(parsed.event, parsed.data);
        }
      } catch {
        // ignore malformed frame
      }
    };

    ws.onclose = () => {
      this.emit('_status', { connected: false });
      if (!this.stopped) {
        this.reconnectTimer = window.setTimeout(() => this.connect(), 2500);
      }
    };

    ws.onerror = () => {
      ws.close();
    };
  }

  disconnect() {
    this.stopped = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.ws?.close();
    this.ws = null;
  }

  private emit(event: string, data: unknown) {
    for (const fn of this.handlers) {
      fn(event, data);
    }
  }
}

export const liveWs = new LiveWsClient();
