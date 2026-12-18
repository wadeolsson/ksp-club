using System.Collections.Generic;
using System.Linq;
using UnityEngine;

namespace KSPClub
{
    /// <summary>
    /// Which agency owns which launch facility.
    ///
    /// Assignments are made by the game master in players.json and written into
    /// each rebuilt save's KSPClubScenario by the merger, so every player's game
    /// knows the whole map of pads without any extra sync.
    ///
    /// The KSC's pad and runway are one site: a player assigned "KSC" may use
    /// either. Site identifiers are KSP's own, the same strings that end up in a
    /// vessel's launchedFrom field, so Making History and Kerbal Konstructs sites
    /// work without being listed here.
    /// </summary>
    public static class LaunchSiteRegistry
    {
        /// <summary>Facility names that all belong to one site.</summary>
        private static readonly Dictionary<string, string[]> Groups =
            new Dictionary<string, string[]>
            {
                { "KSC", new[] { "LaunchPad", "Runway" } },
            };

        private static readonly Dictionary<string, string> Labels =
            new Dictionary<string, string>
            {
                { "KSC",                   "Kerbal Space Center" },
                { "LaunchPad",             "KSC Launch Pad" },
                { "Runway",                "KSC Runway" },
                { "Woomerang_Launch_Site", "Woomerang" },
                { "Desert_Launch_Site",    "Desert Launch Site" },
                { "Desert_Airfield",       "Desert Airfield" },
                { "Island_Airfield",       "Island Airfield" },
            };

        /// <summary>playerId → their home site, as distributed by the merger.</summary>
        public static readonly Dictionary<string, string> Assignments =
            new Dictionary<string, string>();

        /// <summary>Collapse a facility name onto the site that owns it.</summary>
        public static string Normalise(string site)
        {
            if (string.IsNullOrEmpty(site)) return "";
            foreach (var group in Groups)
            {
                if (site == group.Key) return group.Key;
                if (group.Value.Contains(site)) return group.Key;
            }
            return site;
        }

        public static string Label(string site)
        {
            if (string.IsNullOrEmpty(site)) return "an unknown site";
            string key = Normalise(site);
            return Labels.TryGetValue(key, out string label) ? label : key.Replace("_", " ");
        }

        /// <summary>Which agency owns this site, or "" if it is neutral ground.</summary>
        public static string OwnerOf(string site)
        {
            string target = Normalise(site);
            if (string.IsNullOrEmpty(target)) return "";
            foreach (var kv in Assignments)
                if (Normalise(kv.Value) == target) return kv.Key;
            return "";
        }

        public static string HomeSiteOf(string playerId) =>
            Assignments.TryGetValue(playerId, out string site) ? Normalise(site) : "";

        /// <summary>Every launch site this KSP install actually offers.</summary>
        public static List<string> AvailableSites()
        {
            var found = new List<string>();
            try
            {
                var setup = PSystemSetup.Instance;
                if (setup?.LaunchSites != null)
                    foreach (var site in setup.LaunchSites)
                        if (site != null && !string.IsNullOrEmpty(site.name))
                            found.Add(site.name);
            }
            catch (System.Exception e)
            {
                Debug.LogWarning($"[KSPClub] Could not enumerate launch sites: {e.Message}");
            }
            return found;
        }

        // ---------------------------------------------------------------- persistence

        public static void Load(ConfigNode node)
        {
            Assignments.Clear();
            ConfigNode sites = node.GetNode("LAUNCH_SITES");
            if (sites == null) return;

            foreach (string entry in sites.GetValues("site"))
            {
                // "playerId,siteName"
                int comma = entry.IndexOf(',');
                if (comma <= 0 || comma == entry.Length - 1) continue;
                string playerId = entry.Substring(0, comma).Trim();
                string siteName = entry.Substring(comma + 1).Trim();
                if (playerId.Length > 0 && siteName.Length > 0)
                    Assignments[playerId] = siteName;
            }

            if (Assignments.Count > 0)
                Debug.Log($"[KSPClub] Launch sites: " +
                    string.Join(", ", Assignments.Select(kv => $"{kv.Key}={kv.Value}").ToArray()));
        }

        public static void Save(ConfigNode node)
        {
            if (Assignments.Count == 0) return;
            ConfigNode sites = node.AddNode("LAUNCH_SITES");
            foreach (var kv in Assignments)
                sites.AddValue("site", $"{kv.Key},{kv.Value}");
        }
    }

    /// <summary>
    /// Charges a launch-services fee when you lift off from another agency's pad.
    ///
    /// Deliberately a fee rather than a block. Latitude is the real constraint —
    /// an equatorial pad is worth having for interplanetary work, a polar one for
    /// survey constellations — so borrowing a rival's pad should be possible and
    /// should cost something. The merger settles the fee like any other payment.
    /// </summary>
    [KSPAddon(KSPAddon.Startup.Flight, false)]
    public class LaunchSiteFees : MonoBehaviour
    {
        /// <summary>Flat fee per launch from a pad you do not own.</summary>
        public const float BaseFee = 12000f;

        void Start()
        {
            GameEvents.onNewVesselCreated.Add(OnNewVessel);
        }

        void OnDestroy()
        {
            GameEvents.onNewVesselCreated.Remove(OnNewVessel);
        }

        void OnNewVessel(Vessel vessel)
        {
            if (vessel == null) return;

            var cfg = PlayerConfig.Instance;
            if (cfg == null || string.IsNullOrEmpty(cfg.PlayerId)) return;

            string site = LaunchSiteRegistry.Normalise(vessel.launchedFrom);
            if (string.IsNullOrEmpty(site)) return;

            string owner = LaunchSiteRegistry.OwnerOf(site);

            // Your own pad, or neutral ground nobody has been assigned.
            if (string.IsNullOrEmpty(owner) || owner == cfg.PlayerId) return;

            var scenario = KSPClubScenario.Instance;
            if (scenario == null) return;

            scenario.RecordTransaction(new TransactionRecord
            {
                Buyer     = cfg.PlayerId,
                Seller    = owner,
                Resource  = "LaunchServices",
                Amount    = 1,
                TotalCost = BaseFee,
                Timestamp = Planetarium.GetUniversalTime(),
                Kind      = TransactionRecord.KindLaunch,
                Note      = $"{vessel.vesselName} from {LaunchSiteRegistry.Label(site)}",
            });

            string agency = PlayerConfig.KnownPlayers.TryGetValue(owner, out string name)
                ? name : owner;

            ScreenMessages.PostScreenMessage(
                $"Launch services: ◆{BaseFee:N0} payable to {agency} " +
                $"for use of {LaunchSiteRegistry.Label(site)}",
                8f, ScreenMessageStyle.UPPER_CENTER);

            Debug.Log($"[KSPClub] Launch fee ◆{BaseFee:F0} to '{owner}' " +
                      $"for '{vessel.vesselName}' from {site}");
        }
    }
}
