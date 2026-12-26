# DataTable and data asset round trips

Use rows for uniform keyed records and assets for independent lifecycles. For a bad import export a baseline with the project importer, compare row struct, key case, enum values, curve units and soft paths. Reject duplicate keys before conversion. Stage one changed row in a disposable copy and reimport with the same engine version. Compare all other rows semantically, verify a consuming lookup and test an invalid key. Restore from the export if keys drift.
