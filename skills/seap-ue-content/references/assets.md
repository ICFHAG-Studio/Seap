# Asset discovery and loading

When editor discovery succeeds but packaged loading fails, resolve the mounted package and object path through the registry. Check redirectors and primary asset cook rules before adding hard references. Use soft references for optional assets, retain the load handle through use and reject a stale completion after unload. Compare registry presence, staged package and cold load on the target platform; include a missing optional dependency. Confirm mount conventions for the selected packaging backend.
