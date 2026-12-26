---
name: seap-ue-cpp
description: "UE reflection, UObject lifetime and C++ headers; Async threading -> `references/async.md`"
---

# UE reflection, UObject lifetime and C++ headers

Resolve the target module and inspect a neighboring exported class. Match the base type, Unreal prefix and export macro. Use the project template; keep the generated header as the last include and GENERATED_BODY first in the reflected type. Group Blueprint-facing methods, native methods and bindable delegates before the property sections. Expose the smallest usable surface.

## Choose lifetime deliberately

Use default subobjects for components that every instance owns. Do not query a running world from a class default object. For dynamic components establish the owner, attachment, registration and teardown. A raw address in ordinary native storage is not a GC root. Use a tracked strong property for retained objects, a weak handle for observers and a soft reference when loading is deferred. Check the completion still belongs to the same world before applying a load.

## Fault isolation

If native code builds but a designer cannot see a member, check UHT output, specifiers, category, asset parent and loaded binary before recreating the asset. Rebuild reflected changes with the proper target. Exercise construction, map restart and destruction during pending work. Check an existing derived Blueprint as well as a newly created one.

## Open only the matching reference

- Framework ownership and C++ search: `references/ownership.md`
- Thread handoff: `references/async.md`
