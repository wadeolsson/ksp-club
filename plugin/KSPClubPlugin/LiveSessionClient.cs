using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace KSPClub
{
    /// <summary>What one peer is doing right now, as last reported.</summary>
    public class PeerState
    {
        public string PlayerId  = "";
        public string Agency    = "";
        public double Ut;
        public string VesselName = "";
        public string Situation  = "";
        public string BodyName   = "";
        public double Altitude;
        public double Speed;
        public DateTime LastUpdate = DateTime.MinValue;

        public bool Stale => (DateTime.UtcNow - LastUpdate).TotalSeconds > 20;
    }

    /// <summary>
    /// TCP client for the live session relay.
    ///
    /// All socket work happens on a background thread; the game thread only
    /// ever touches concurrent queues and a lock-guarded peer table. Nothing in
    /// this file calls a Unity or KSP API, which keeps it safe to run off the
    /// main thread and testable on its own.
    ///
    /// Connection loss is normal rather than exceptional: KSP tears the socket
    /// down on every scene change, so the client reconnects on its own and the
    /// relay treats a repeat hello as a replacement.
    /// </summary>
    public class LiveSessionClient
    {
        public enum Status { Offline, Connecting, Connected, Failed }

        private const int ReconnectDelayMs = 4000;
        private const int ReadTimeoutMs    = 120000;

        private readonly object _peerLock = new object();
        private readonly Dictionary<string, PeerState> _peers =
            new Dictionary<string, PeerState>();

        private readonly ConcurrentQueue<string> _outbox = new ConcurrentQueue<string>();
        private readonly ConcurrentQueue<string> _chatLog = new ConcurrentQueue<string>();

        private Thread? _worker;
        private volatile bool _running;
        private volatile Status _status = Status.Offline;
        private volatile string _lastError = "";
        private volatile float _driftSeconds;

        public string Host { get; private set; } = "";
        public int    Port { get; private set; }
        public string SessionKey { get; private set; } = "";
        public string PlayerId { get; private set; } = "";
        public string Agency { get; private set; } = "";

        public Status  State     => _status;
        public string  LastError => _lastError;
        public float   Drift     => _driftSeconds;
        public bool    IsRunning => _running;

        /// <summary>Chat lines the UI has not shown yet.</summary>
        public bool TryDequeueChat(out string line)
        {
            line = "";
            return _chatLog.TryDequeue(out line!);
        }

        public List<PeerState> Peers()
        {
            lock (_peerLock) return new List<PeerState>(_peers.Values);
        }

        public int PeerCount
        {
            get { lock (_peerLock) return _peers.Count; }
        }

        // ------------------------------------------------------------ control

        public void Connect(string host, int port, string key, string playerId, string agency)
        {
            Disconnect();

            Host = host; Port = port; SessionKey = key;
            PlayerId = playerId; Agency = agency;

            _lastError = "";
            _status = Status.Connecting;
            _running = true;

            _worker = new Thread(Run) { IsBackground = true, Name = "KSPClubLive" };
            _worker.Start();
        }

        public void Disconnect()
        {
            if (!_running) return;
            _running = false;
            Send("{\"t\":\"bye\"}");

            try { _worker?.Join(1500); } catch (Exception) { }
            _worker = null;
            _status = Status.Offline;

            lock (_peerLock) _peers.Clear();
        }

        /// <summary>Queue a raw JSON line for sending.</summary>
        public void Send(string json)
        {
            if (!string.IsNullOrEmpty(json)) _outbox.Enqueue(json);
        }

        public void SendChat(string text)
        {
            if (string.IsNullOrEmpty(text)) return;
            Send(MiniJson.Stringify(new Dictionary<string, object>
            {
                { "t", "chat" }, { "text", text },
            }));
        }

        /// <summary>Report where this player is. Called from the game thread.</summary>
        public void SendState(double ut, Dictionary<string, object>? activeVessel)
        {
            var payload = new Dictionary<string, object>
            {
                { "t", "state" },
                { "ut", ut },
                { "vessels", activeVessel == null
                    ? new List<object>()
                    : new List<object> { activeVessel } },
            };
            Send(MiniJson.Stringify(payload));
        }

        // ------------------------------------------------------------- worker

        private void Run()
        {
            while (_running)
            {
                TcpClient? client = null;
                try
                {
                    _status = Status.Connecting;
                    client = new TcpClient();
                    client.Connect(Host, Port);
                    client.ReceiveTimeout = ReadTimeoutMs;

                    using (NetworkStream stream = client.GetStream())
                    using (var reader = new StreamReader(stream, Encoding.UTF8))
                    using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
                    {
                        writer.AutoFlush = true;
                        writer.Write(MiniJson.Stringify(new Dictionary<string, object>
                        {
                            { "t", "hello" },
                            { "player", PlayerId },
                            { "agency", Agency },
                            { "ut", 0.0 },
                            { "key", SessionKey },
                        }) + "\n");

                        _status = Status.Connected;
                        _lastError = "";

                        Pump(reader, writer);
                    }
                }
                catch (Exception e)
                {
                    _lastError = e.Message;
                    _status = Status.Failed;
                }
                finally
                {
                    try { client?.Close(); } catch (Exception) { }
                    lock (_peerLock) _peers.Clear();
                }

                // Reconnect unless we were told to stop.
                for (int waited = 0; _running && waited < ReconnectDelayMs; waited += 100)
                    Thread.Sleep(100);
            }

            _status = Status.Offline;
        }

        private void Pump(StreamReader reader, StreamWriter writer)
        {
            while (_running)
            {
                // Flush anything the game thread queued.
                string outgoing;
                while (_outbox.TryDequeue(out outgoing))
                    writer.Write(outgoing + "\n");

                // Read whatever has arrived without blocking the send side.
                while (_running && reader.Peek() >= 0)
                {
                    string? line = reader.ReadLine();
                    if (line == null) return;
                    Handle(line);
                }

                Thread.Sleep(50);
            }
        }

        private void Handle(string line)
        {
            var msg = MiniJson.ParseObject(line);
            if (msg == null) return;

            switch (MiniJson.GetString(msg, "t"))
            {
                case "welcome":
                    foreach (object raw in MiniJson.GetList(msg, "peers"))
                        UpsertSummary(raw as Dictionary<string, object>);
                    break;

                case "join":
                    UpsertSummary(msg);
                    _chatLog.Enqueue($"— {MiniJson.GetString(msg, "player")} joined the session");
                    break;

                case "leave":
                {
                    string who = MiniJson.GetString(msg, "player");
                    lock (_peerLock) _peers.Remove(who);
                    _chatLog.Enqueue($"— {who} left the session");
                    break;
                }

                case "state":
                    ApplyState(msg);
                    break;

                case "chat":
                    _chatLog.Enqueue(
                        $"{MiniJson.GetString(msg, "player")}: {MiniJson.GetString(msg, "text")}");
                    break;

                case "drift":
                    _driftSeconds = (float)MiniJson.GetDouble(msg, "worst");
                    break;

                case "error":
                    _lastError = MiniJson.GetString(msg, "reason", "refused");
                    _status = Status.Failed;
                    _running = false;
                    break;
            }
        }

        private void UpsertSummary(Dictionary<string, object>? node)
        {
            if (node == null) return;
            string id = MiniJson.GetString(node, "player");
            if (string.IsNullOrEmpty(id)) return;

            lock (_peerLock)
            {
                PeerState? peer;
                if (!_peers.TryGetValue(id, out peer))
                {
                    peer = new PeerState { PlayerId = id };
                    _peers[id] = peer;
                }
                peer.Agency = MiniJson.GetString(node, "agency", peer.Agency);
                peer.Ut = MiniJson.GetDouble(node, "ut", peer.Ut);
                peer.LastUpdate = DateTime.UtcNow;
            }
        }

        private void ApplyState(Dictionary<string, object> msg)
        {
            string id = MiniJson.GetString(msg, "player");
            if (string.IsNullOrEmpty(id)) return;

            lock (_peerLock)
            {
                PeerState? peer;
                if (!_peers.TryGetValue(id, out peer))
                {
                    peer = new PeerState { PlayerId = id };
                    _peers[id] = peer;
                }

                peer.Ut = MiniJson.GetDouble(msg, "ut", peer.Ut);
                peer.LastUpdate = DateTime.UtcNow;

                var vessels = MiniJson.GetList(msg, "vessels");
                if (vessels.Count > 0)
                {
                    var v = vessels[0] as Dictionary<string, object>;
                    peer.VesselName = MiniJson.GetString(v, "name", "—");
                    peer.Situation  = MiniJson.GetString(v, "sit");
                    peer.BodyName   = MiniJson.GetString(v, "body");
                    peer.Altitude   = MiniJson.GetDouble(v, "alt");
                    peer.Speed      = MiniJson.GetDouble(v, "spd");
                }
                else
                {
                    peer.VesselName = "";
                    peer.Situation  = "";
                }
            }
        }
    }
}
