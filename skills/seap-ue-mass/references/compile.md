# Diagnose Mass compile and link errors

Pin the engine revision, target and enabled Mass/StateTree plugins. Classify the first failure as missing header/type, override mismatch, UHT/reflection, template constraint or link failure; do not fix later cascade errors first.

- For missing or moved types, locate the declaration in the pinned engine and verify the owning module, public header, plugin and consuming `.Build.cs`. For example, check `Mass/EntityFragments.h` for the fragment types you actually use rather than guessing at a header from an older version. Verify a StateTree class exists and fits the interface before substituting it.
- For an `override` error, read the exact base declaration, including parameter types, qualifiers and namespace. If `ConfigureQueries` takes `const TSharedRef<FMassEntityManager>&` in that revision, an `FMassEntityManager&` overload is not the same override. Reduce the first failing query to one required fragment, verify its registration and access, then restore requirements one at a time.
- A reflected struct used by value needs its definition visible to UHT; a link error such as `LNK2019` after a clean compile points instead to missing module linkage, export macro or definition. For runtime automation create `UMassProcessor` subclasses through `NewObject` with a suitable outer and lifetime, not as stack-allocated C++ fixtures.

Run the project's targeted UBT lane for the affected target and verify the final build result before reading runtime logs. Regenerate project files only for a diagnosed need. A failed link can leave a previously built DLL on disk.
