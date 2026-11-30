---
name: cpp-plugin
description: "C++ shared library a host program loads: extern C entry points, symbol visibility, building with the host's compiler and flags, an exception barrier on every callback, host types and pointers kept in the adapter, patches to a pinned host, debugging the host under gdb. Load when writing or changing a plugin's entry points or callbacks, the host crashes in plugin code, or the host source needs a patch."
tags: [cpp, backend, standards]
---

# Host Plugin

A plugin is a shared library that a host program loads at run time: a game AI, an editor extension, an audio effect. The host owns the process, the main loop and the threads. This skill keeps the plugin a thin adapter over the core in {{ skill_link("cpp-architecture") }}.

## Entry points

```cpp
extern "C" PILOT_EXPORT void GetAiName(char* name)
{
	std::strncpy(name, "Pilot", 63);
}

extern "C" PILOT_EXPORT void GetNewAI(std::shared_ptr<host::GameInterface>& out)
{
	out = std::make_shared<PilotPlugin>();
}
```

- Copy each entry point's exact name and signature from a plugin the host already ships. The host finds them by name with `dlsym`, so a typo loads nothing and gives no compile error.
- Mark the entry points `extern "C"`, so the names are not mangled.
- Build with `-fvisibility=hidden` and export the entry points alone, through the host's export macro or `__attribute__((visibility("default")))`. Two plugins then cannot clash on a helper's name.
- The object an entry point creates is the composition root from {{ skill_link("cpp-ports") }}.

## Building against the host

- Build the plugin with the compiler, standard library, build type and flags the host was built with. A C++ object passed across the boundary has the layout of the side that built it.
- Pin the host to one version. Rebuild the plugin after every host change.
- Link the host's own copies of shared libraries. A second copy of one library in the process holds a second copy of its globals.
- Include host headers as `SYSTEM`, so the host's warnings stay out of your build. {{ skill_link("cpp-cmake") }} covers adding the plugin to the host's build.

## The exception barrier

```cpp
void PilotPlugin::onTurnStart(host::Callback& callback)
{
	try
	{
		runner_.start(snapshot(callback));
	}
	catch(const std::exception& error)
	{
		log_.error("turn start failed: {}", error.what());
		callback.endTurn();
	}
}
```

- Wrap the body of every function the host calls in `try` and `catch`. An exception that escapes into the host ends the process. It can also leave the host's state half changed.
- Answer the host in the `catch` with the safe reply it expects: end the turn, skip the choice, take the first option.
- Log the failure through the host's logger, so it sits among the host's lines.

## Host types and pointers

- Convert host objects to core values at the start of each callback. The core sees no host type.
- Keep a host pointer only for as long as the host documents it as valid. Store the object's id and look it up again on the next call.
- Read a host rule, such as a cost or a limit, from the host at run time. A copied formula drifts on the next host version.
- Learn which thread the host calls each function on. {{ skill_link("cpp-concurrency") }} covers a host that calls back on its own thread.

## Patching the host

- Change the host only when the plugin cannot reach what it needs through the host's interface.
- Keep each change as a patch file in the plugin's repository, named for what it enables. Apply it to the pinned host checkout as one commit there.
- Keep a patch small. A large patch must be redone on every host upgrade.

## Debugging a crash

- Build the host and the plugin with symbols, `RelWithDebInfo` or `Debug`.
- Run the host under `gdb -batch -ex run -ex 'thread apply all bt' --args <host command>` in the same container that built it.
- Read the frame where control first enters plugin code. A common cause there is a host pointer kept after the host freed its object.

## Closing check

```bash
nm -D --defined-only build/<plugin path>/libpilot_plugin.so | grep ' T '
```

The output lists the entry points the host looks up, and nothing else when visibility is hidden. A run of the host that loads the plugin and plays one turn then proves the load. Then run the closing commands in {{ skill_link("cpp") }}.
