KSP CLUB Plugin v0.6.0
======================

Asynchronous multiplayer for Kerbal Space Program 1.12.5. Everyone plays
their own copy at their own pace; a weekly merge reconciles the lot into one
shared universe.

Installation
------------
Delete any older KSPClubPlugin/ folder first, then unzip this one into your
KSP GameData/ directory. Keep your PluginData/player.cfg if you have one.

  GameData/
    KSPClubPlugin/
      KSPClubPlugin.dll
      icon_sync.png  icon_transfer.png  icon_fuel.png  icon_tanker.png
      Parts/Intel/contact.cfg   <- required, even with fog of war off
      PluginData/               <- your player.cfg lives here (auto-created)

Parts/Intel/contact.cfg defines the placeholder craft that a tracking-station
contact appears as. A save containing one will not load without it.

First Run
---------
Create (or load) a Career save named exactly KSP_CLUB. A setup dialog appears
at the Space Centre: enter the player ID your game master registered for you,
your agency name, an orbit colour, and a GitHub token with the `repo` scope.

What It Does
------------
- Stamps playerID on every vessel you create or launch
- Submits your save and downloads each week's merged universe
- Per-player subspaces: you keep your own universe clock, and everyone
  else's craft are projected forward into it
- Launch facility ownership, and a fee for launching from somebody else's
- Fuel tankers: sell fuel to other agencies in orbit or on the ground
- Diplomatic relations: Friendly / Neutral / Hostile, per agency
- Weekly news, and a hall of fame for who did each thing first
- Live sessions: fly at the same time as other players over a relay
- Fog of war (off unless your club enables it): rival craft appear as
  tracking contacts at the orbit you last observed, not as themselves
- Warns you off the stock Kerbals (Jeb, Val, Bill, Bob) and blocks you
  from recovering or terminating another player's vessels

Setup guide
-----------
https://github.com/wadeolsson/ksp-club/blob/main/docs/onboarding.md

Source
------
https://github.com/wadeolsson/ksp-club
