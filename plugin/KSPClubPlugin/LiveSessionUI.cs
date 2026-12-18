using System.Collections.Generic;
using UnityEngine;

namespace KSPClub
{
    /// <summary>
    /// The live session: presence, telemetry and chat with players who are
    /// flying right now.
    ///
    /// Scope is deliberate. Everything here rides on KSP's on-rails state —
    /// orbits, situations, altitudes — which is fully deterministic and cheap
    /// to exchange. Nothing attempts to synchronise physics inside the 2.5 km
    /// bubble, and nothing spawns another player's craft into your save. That
    /// boundary is why a dropped connection costs you a session rather than a
    /// career: the relay never writes to the ledger, and the weekly merge
    /// remains the only thing that does.
    ///
    /// Rendezvous works through subspaces. Both players sync their clocks
    /// forward to a common UT in the merge, then fly at the same wall-clock
    /// time; the drift readout tells them whether they are still together.
    /// </summary>
    [KSPAddon(KSPAddon.Startup.EveryScene, false)]
    public class LiveSessionUI : MonoBehaviour
    {
        public static LiveSessionClient Client { get; } = new LiveSessionClient();

        private const float StateIntervalSeconds = 2f;
        private const int   MaxChatLines = 60;

        private static readonly List<string> _chat = new List<string>();
        private static bool _windowOpen;
        private static Rect _window = new Rect(60, 60, 420, 460);
        private static Vector2 _chatScroll;
        private static string _draft = "";

        private float _nextStateAt;

        // ------------------------------------------------------------ gameplay

        void Update()
        {
            string line;
            while (Client.TryDequeueChat(out line))
            {
                _chat.Add(line);
                if (_chat.Count > MaxChatLines) _chat.RemoveAt(0);
                _chatScroll.y = float.MaxValue;
            }

            if (Client.State != LiveSessionClient.Status.Connected) return;
            if (Time.unscaledTime < _nextStateAt) return;
            _nextStateAt = Time.unscaledTime + StateIntervalSeconds;

            Client.SendState(CurrentUt(), DescribeActiveVessel());
        }

        private static double CurrentUt()
        {
            try { return Planetarium.GetUniversalTime(); }
            catch (System.Exception) { return 0; }
        }

        /// <summary>
        /// Snapshot the player's active vessel as plain values.
        ///
        /// Orbital elements are included so a future version can draw peer
        /// orbits on the map; the panel itself only needs the summary fields.
        /// </summary>
        private static Dictionary<string, object>? DescribeActiveVessel()
        {
            Vessel v;
            try { v = FlightGlobals.ActiveVessel; }
            catch (System.Exception) { return null; }

            if (v == null) return null;

            var record = new Dictionary<string, object>
            {
                { "id",   (double)v.persistentId },
                { "name", v.vesselName ?? "" },
                { "sit",  v.situation.ToString() },
                { "body", v.mainBody != null ? v.mainBody.bodyName : "" },
                { "alt",  v.altitude },
                { "spd",  v.srfSpeed },
            };

            Orbit o = v.orbit;
            if (o != null)
            {
                record["sma"] = o.semiMajorAxis;
                record["ecc"] = o.eccentricity;
                record["inc"] = o.inclination;
                record["lan"] = o.LAN;
                record["aop"] = o.argumentOfPeriapsis;
                record["mna"] = o.meanAnomalyAtEpoch;
                record["eph"] = o.epoch;
                record["ref"] = o.referenceBody != null
                    ? (double)o.referenceBody.flightGlobalsIndex : -1.0;
            }
            return record;
        }

        // ------------------------------------------------------------------ UI

        void OnGUI()
        {
            if (!_windowOpen) return;
            GUI.skin = HighLogic.Skin;
            _window = GUILayout.Window(
                GetInstanceID(), _window, DrawWindow, "KSP CLUB — Live Session");
        }

        public static void Toggle() => _windowOpen = !_windowOpen;

        private void DrawWindow(int id)
        {
            GUILayout.BeginVertical();

            DrawStatusLine();
            GUILayout.Space(6);
            DrawPeers();
            GUILayout.Space(6);
            DrawChat();
            GUILayout.Space(4);
            DrawControls();

            GUILayout.EndVertical();
            GUI.DragWindow();
        }

        private void DrawStatusLine()
        {
            string text;
            Color colour;

            switch (Client.State)
            {
                case LiveSessionClient.Status.Connected:
                    text = $"Connected to {Client.Host}:{Client.Port}  "
                         + $"({Client.PeerCount} peer{(Client.PeerCount == 1 ? "" : "s")})";
                    colour = Color.green;
                    break;
                case LiveSessionClient.Status.Connecting:
                    text = $"Connecting to {Client.Host}:{Client.Port}…";
                    colour = Color.yellow;
                    break;
                case LiveSessionClient.Status.Failed:
                    text = $"Disconnected — {Client.LastError}";
                    colour = new Color(1f, 0.5f, 0.5f);
                    break;
                default:
                    text = "Offline";
                    colour = Color.gray;
                    break;
            }

            var style = new GUIStyle(GUI.skin.label);
            style.normal.textColor = colour;
            GUILayout.Label(text, style);

            if (Client.State == LiveSessionClient.Status.Connected)
            {
                float drift = Client.Drift;
                var driftStyle = new GUIStyle(GUI.skin.label);
                driftStyle.normal.textColor =
                    drift < 60f ? Color.green :
                    drift < 3600f ? Color.yellow : new Color(1f, 0.5f, 0.5f);

                GUILayout.Label(
                    drift < 1f
                        ? "Clocks aligned — you are in the same subspace"
                        : $"Clock drift: {FormatDuration(drift)}"
                          + (drift >= 3600f ? "  (too far apart to rendezvous)" : ""),
                    driftStyle);
            }
        }

        private void DrawPeers()
        {
            GUILayout.Label("In session:");
            var peers = Client.Peers();

            if (peers.Count == 0)
            {
                GUILayout.Label("   nobody else yet");
                return;
            }

            foreach (PeerState p in peers)
            {
                string who = string.IsNullOrEmpty(p.Agency) ? p.PlayerId : p.Agency;
                string what = string.IsNullOrEmpty(p.VesselName)
                    ? "in the space centre"
                    : $"{p.VesselName} — {Pretty(p.Situation)}"
                      + (string.IsNullOrEmpty(p.BodyName) ? "" : $" at {p.BodyName}")
                      + (p.Altitude > 0 ? $", {FormatDistance(p.Altitude)}" : "");

                var style = new GUIStyle(GUI.skin.label);
                if (p.Stale) style.normal.textColor = Color.gray;

                GUILayout.Label($"   {who}", style);
                GUILayout.Label($"      {what}", style);
            }
        }

        private void DrawChat()
        {
            GUILayout.Label("Session chat:");
            _chatScroll = GUILayout.BeginScrollView(_chatScroll, GUILayout.Height(140));
            foreach (string line in _chat) GUILayout.Label(line);
            GUILayout.EndScrollView();

            GUILayout.BeginHorizontal();
            _draft = GUILayout.TextField(_draft, 300);
            bool send = GUILayout.Button("Send", GUILayout.Width(60));
            GUILayout.EndHorizontal();

            if (send && !string.IsNullOrEmpty(_draft))
            {
                Client.SendChat(_draft);
                _draft = "";
            }
        }

        private void DrawControls()
        {
            GUILayout.BeginHorizontal();

            if (Client.IsRunning)
            {
                if (GUILayout.Button("Leave session")) Client.Disconnect();
            }
            else
            {
                if (GUILayout.Button("Join session")) JoinFromConfig();
            }

            if (GUILayout.Button("Close", GUILayout.Width(70))) _windowOpen = false;

            GUILayout.EndHorizontal();

            if (!Client.IsRunning)
                GUILayout.Label(
                    "Host, port and key come from player.cfg (liveHost / livePort / liveKey).",
                    new GUIStyle(GUI.skin.label) { wordWrap = true, fontSize = 11 });
        }

        private static void JoinFromConfig()
        {
            var cfg = PlayerConfig.Instance;
            if (cfg == null || string.IsNullOrEmpty(cfg.PlayerId))
            {
                ScreenMessages.PostScreenMessage(
                    "Set your player ID before joining a live session.",
                    6f, ScreenMessageStyle.UPPER_CENTER);
                return;
            }

            if (string.IsNullOrEmpty(cfg.LiveHost))
            {
                ScreenMessages.PostScreenMessage(
                    "No relay host set. Add liveHost to player.cfg.",
                    6f, ScreenMessageStyle.UPPER_CENTER);
                return;
            }

            Client.Connect(cfg.LiveHost, cfg.LivePort, cfg.LiveKey,
                           cfg.PlayerId, cfg.AgencyName);
        }

        // --------------------------------------------------------- formatting

        private static string Pretty(string situation)
        {
            if (string.IsNullOrEmpty(situation)) return "";
            return situation.Replace("_", " ").ToLowerInvariant();
        }

        private static string FormatDistance(double metres)
        {
            if (metres >= 1_000_000) return $"{metres / 1000.0:N0} km";
            if (metres >= 1000) return $"{metres / 1000.0:N1} km";
            return $"{metres:N0} m";
        }

        /// <summary>Durations in KSP days, which is how players think about time.</summary>
        private static string FormatDuration(double seconds)
        {
            double days = seconds / (6 * 3600);
            if (days >= 1) return $"{days:N1} KSP days";
            if (seconds >= 3600) return $"{seconds / 3600:N1} hours";
            return $"{seconds:N0} s";
        }
    }
}
