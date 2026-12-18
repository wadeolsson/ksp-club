using System;
using System.Collections;
using System.IO;
using KSP.UI.Screens;
using UnityEngine;

namespace KSPClub
{
    /// <summary>
    /// Space Center toolbar button for manual save submission and sync status.
    /// Adds a button to the stock application launcher toolbar.
    /// </summary>
    [KSPAddon(KSPAddon.Startup.SpaceCentre, false)]
    public class SaveSyncUI : MonoBehaviour
    {
        private ApplicationLauncherButton? _button;
        private bool _submitting;

        // ------------------------------------------------------------------ lifecycle

        void Start()
        {
            GameEvents.onGUIApplicationLauncherReady.Add(AddButton);
        }

        void OnDestroy()
        {
            GameEvents.onGUIApplicationLauncherReady.Remove(AddButton);
            if (_button != null)
                ApplicationLauncher.Instance.RemoveModApplication(_button);
        }

        // ------------------------------------------------------------------ toolbar button

        void AddButton()
        {
            if (_button != null) return;
            _button = ApplicationLauncher.Instance.AddModApplication(
                OnButtonClick, OnButtonClick,
                null, null, null, null,
                ApplicationLauncher.AppScenes.SPACECENTER,
                MakeIcon()
            );
        }

        void OnButtonClick()
        {
            if (_button != null) _button.SetFalse(false);

            if (!PlayerConfig.Instance.SyncConfigured)
            {
                PlayerConfig.Instance.ShowSetupDialog();
                return;
            }

            ShowSyncDialog();
        }

        // ------------------------------------------------------------------ sync dialog

        void ShowSyncDialog()
        {
            var cfg = PlayerConfig.Instance;
            if (cfg == null)
            {
                Debug.LogError("[KSPClub] PlayerConfig.Instance is null in ShowSyncDialog");
                return;
            }

            PopupDialog.SpawnPopupDialog(
                new Vector2(0.5f, 0.5f),
                new Vector2(0.5f, 0.5f),
                new MultiOptionDialog(
                    "KSPClubSync",
                    $"<b>KSP CLUB Sync</b>\n\n" +
                    $"Player: <b>{cfg.PlayerId}</b>\n" +
                    $"Save:   <b>{cfg.SaveName}</b>\n" +
                    $"Repo:   {cfg.RepoOwner}/{cfg.RepoName}\n\n" +
                    "Submit your save to the club for this week's merge.\n" +
                    "The game will be saved first.",
                    "KSP CLUB — Save Sync",
                    HighLogic.UISkin,
                    380f,
                    new DialogGUIButton("Submit My Save", OnSubmitClicked),
                    new DialogGUIButton("News",          ShowNewsDialog, true),
                    new DialogGUIButton("Relations",     ShowRelationsDialog, true),
                    new DialogGUIButton("Live Session",  LiveSessionUI.Toggle, true),
                    new DialogGUIButton("Settings",      () => PlayerConfig.Instance?.ShowSetupDialog(), true),
                    new DialogGUIButton("Close",         null, true)
                ),
                false,
                HighLogic.UISkin
            );
        }

        void OnSubmitClicked()
        {
            if (_submitting) return;
            StartCoroutine(SubmitSave());
        }

        // ------------------------------------------------------------------ news dialog

        void ShowNewsDialog() => SpawnNewsDialog();

        public static void ShowNewsStatic() => SpawnNewsDialog();

        static void SpawnNewsDialog()
        {
            var news = PlayerConfig.LatestNews;

            string body;
            if (news.Count == 0)
            {
                body = "No news yet.\n\nSubmit your save and run the merge to generate the first report.";
            }
            else
            {
                var sb = new System.Text.StringBuilder();
                foreach (var line in news)
                {
                    sb.Append("• ");
                    sb.AppendLine(line);
                }
                body = sb.ToString().TrimEnd();
            }

            PopupDialog.SpawnPopupDialog(
                new Vector2(0.5f, 0.5f), new Vector2(0.5f, 0.5f),
                new MultiOptionDialog(
                    "KSPClubNews",
                    body,
                    "KSP CLUB — Weekly Report",
                    HighLogic.UISkin,
                    440f,
                    new DialogGUIButton("Close", null, true)
                ),
                false, HighLogic.UISkin);
        }

        // ------------------------------------------------------------------ relations dialog

        void ShowRelationsDialog()
        {
            var cfg = PlayerConfig.Instance;
            if (cfg == null) return;

            var known = PlayerConfig.KnownPlayers;
            if (known.Count == 0)
            {
                PopupDialog.SpawnPopupDialog(
                    new Vector2(0.5f, 0.5f), new Vector2(0.5f, 0.5f),
                    new MultiOptionDialog("KSPClubRelNone",
                        "No other players detected in this save yet.\n\n" +
                        "Load the latest merged save to see other agencies.",
                        "KSP CLUB — Relations",
                        HighLogic.UISkin,
                        new DialogGUIButton("OK", null, true)),
                    false, HighLogic.UISkin);
                return;
            }

            // Build one row per known player
            var elements = new System.Collections.Generic.List<DialogGUIBase>();
            elements.Add(new DialogGUILabel(
                "Set your stance toward other agencies.\n" +
                "Affects orbit brightness and future CommNet routing."));

            foreach (var kv in known)
            {
                string pid    = kv.Key;
                string agency = string.IsNullOrEmpty(kv.Value) ? pid : kv.Value;
                Relation cur  = cfg.GetRelation(pid);

                string label  = $"<b>{agency}</b>  —  currently: <b>{cur}</b>";
                elements.Add(new DialogGUILabel(label));
                elements.Add(new DialogGUIHorizontalLayout(
                    new DialogGUIButton("Friendly", () => { cfg.SetRelation(pid, Relation.Friendly); ShowRelationsDialog(); }, true),
                    new DialogGUIButton("Neutral",  () => { cfg.SetRelation(pid, Relation.Neutral);  ShowRelationsDialog(); }, true),
                    new DialogGUIButton("Hostile",  () => { cfg.SetRelation(pid, Relation.Hostile);  ShowRelationsDialog(); }, true)
                ));
            }

            elements.Add(new DialogGUIButton("Close", null, true));

            PopupDialog.SpawnPopupDialog(
                new Vector2(0.5f, 0.5f), new Vector2(0.5f, 0.5f),
                new MultiOptionDialog(
                    "KSPClubRelations",
                    "",
                    "KSP CLUB — Diplomatic Relations",
                    HighLogic.UISkin,
                    420f,
                    elements.ToArray()),
                false, HighLogic.UISkin);
        }

        // ------------------------------------------------------------------ submission pipeline

        IEnumerator SubmitSave()
        {
            _submitting = true;
            var cfg = PlayerConfig.Instance;

            // Step 1 — trigger a KSP save so the file on disk is current
            ScreenMessages.PostScreenMessage(
                "[KSP CLUB] Saving game...", 5f, ScreenMessageStyle.UPPER_CENTER);

            GamePersistence.SaveGame("persistent", HighLogic.SaveFolder, SaveMode.OVERWRITE);

            yield return null; // wait one frame for write to complete

            // Construct the full path ourselves — SaveGame return value is just the filename
            string savedPath = Path.Combine(
                KSPUtil.ApplicationRootPath, "saves",
                HighLogic.SaveFolder, "persistent.sfs");

            if (!File.Exists(savedPath))
            {
                ShowResult(false, $"Could not find save file at:\n{savedPath}\n\nTry saving manually first.");
                _submitting = false;
                yield break;
            }

            // Step 2 — stamp Kerbals into the file (no per-Kerbal save event in KSP)
            PlayerConfig.Instance.StampKerbalsInFile(savedPath);

            // Step 3 — read the save file from disk
            byte[]? saveData = null;
            try   { saveData = File.ReadAllBytes(savedPath); }
            catch (Exception ex)
            {
                ShowResult(false, $"Could not read save file:\n{ex.Message}");
                _submitting = false;
                yield break;
            }

            ScreenMessages.PostScreenMessage(
                "[KSP CLUB] Uploading save...", 60f, ScreenMessageStyle.UPPER_CENTER);

            var client      = cfg.MakeClient();
            string repoPath = $"submissions/{cfg.PlayerId}/persistent.sfs";

            // Step 3 — get current SHA (needed to update an existing file)
            string? currentSha = null;
            yield return client.GetSha(repoPath, sha => currentSha = sha);

            // Step 4 — upload
            bool ok = false;
            string dateStr = DateTime.UtcNow.ToString("yyyy-MM-dd");
            yield return client.PutFile(
                repoPath, saveData,
                $"submission: {cfg.PlayerId} {dateStr}",
                currentSha,
                result => ok = result);

            ScreenMessages.PostScreenMessage("", 0f, ScreenMessageStyle.UPPER_CENTER);

            ShowResult(ok,
                ok  ? $"Save submitted successfully!\nYour game master can now run the merge." :
                      "Upload failed. Check your GitHub token and internet connection.");

            _submitting = false;
        }

        // ------------------------------------------------------------------ helpers

        private static void ShowResult(bool success, string message)
        {
            PopupDialog.SpawnPopupDialog(
                new Vector2(0.5f, 0.5f), new Vector2(0.5f, 0.5f),
                new MultiOptionDialog(
                    "KSPClubResult",
                    (success ? "✓ " : "✗ ") + message,
                    success ? "KSP CLUB — Submitted!" : "KSP CLUB — Error",
                    HighLogic.UISkin,
                    new DialogGUIButton("OK", null, true)),
                false, HighLogic.UISkin);
        }

        private static Texture2D MakeIcon()
        {
            var tex = GameDatabase.Instance?.GetTexture("KSPClubPlugin/icon_sync", false);
            if (tex != null) return tex;
            // Fallback
            const int size = 38;
            tex = new Texture2D(size, size, TextureFormat.RGBA32, false);
            var blue  = new Color(0.18f, 0.52f, 0.90f, 1f);
            var white = Color.white;
            for (int y = 0; y < size; y++)
            for (int x = 0; x < size; x++)
            {
                bool border = x < 2 || x >= size - 2 || y < 2 || y >= size - 2;
                tex.SetPixel(x, y, border ? white : blue);
            }

            tex.Apply();
            return tex;
        }
    }
}
