---
name: cpp-concurrency
description: "C++ threads: one thread by default, std::jthread with stop tokens, one mutex per group of shared fields, condition waits with a predicate, work handed off from a host's callback thread, parallel loops, ThreadSanitizer. Load when adding a thread, lock, atomic or queue, a host calls back on its own thread, a run hangs or deadlocks, or a sanitizer reports a race."
commit_lint: rules/lint.yml
tags: [cpp, backend, standards]
---

# Concurrency

C++ compiles a data race without a word, and the race then fails one run in a thousand. This skill keeps threads few and their shared state small. The race method is {{ skill_link("testing-races") }}.

## One thread first

- Write the core as single-threaded code over values. A decision that reads a port and returns a plan needs no lock.
- Add a thread for one of two causes: a host that forbids blocking on its own thread, or a profile that names CPU work worth splitting.

## Owning a thread

```cpp
class TurnRunner
{
public:
	explicit TurnRunner(Turn& turn)
		: worker_([this, &turn](std::stop_token stop) { run(stop, turn); })
	{
	}

	void start(Snapshot snapshot);

private:
	void run(std::stop_token stop, Turn& turn);

	std::mutex mutex_;
	std::condition_variable_any ready_;
	std::optional<Snapshot> pending_;
	std::jthread worker_;
};
```

- Own each thread through a `std::jthread` member. Its destructor requests stop and joins, so the thread never outlives the object. `detach` appears nowhere.
- Declare the `std::jthread` last. C++ destroys members in reverse order, so the thread stops before the state it reads goes away.
- Pass the `std::stop_token` into the loop, and check it at every wait and between steps.

## Shared state

- Put every field that two threads touch behind one mutex, declared beside them. A reader who sees the mutex sees what it guards.
- Lock with `std::scoped_lock` or `std::unique_lock` over the smallest block that reads or writes the fields. Copy what you need out, then release.
- Call no host function, callback or port while holding a lock. The host takes its own locks, and two lock orders deadlock.
- Use `std::atomic<bool>` or `std::atomic<int>` for one flag or one counter. Two values that must agree go behind a mutex.
- Keep the default memory order. A weaker order needs a measurement and a proof.

## Waiting

```cpp
void TurnRunner::run(std::stop_token stop, Turn& turn)
{
	while(!stop.stop_requested())
	{
		std::unique_lock lock(mutex_);
		if(!ready_.wait(lock, stop, [this] { return pending_.has_value(); }))
			return;
		Snapshot snapshot = std::move(*pending_);
		pending_.reset();
		lock.unlock();
		turn.play(snapshot);
	}
}
```

- Wait on a condition with a predicate, always. A wait without one wakes for no reason and misses a signal sent before it started.
- Use `std::condition_variable_any` with the stop token, so a stop request ends the wait.
- Notify after the state changes, under the lock or just after it.

## Host callbacks

- A host that calls your code on its own thread expects the call to return soon. A callback that waits there for the host to answer a command it sends deadlocks on itself.
- Record the event in the shared state, notify the worker and return. The worker runs the turn and sends every command from its own thread.
- Copy what the worker needs out of the host's objects inside the callback. A pointer into host state is valid only while the host says so.
- Tell the host the turn has ended from the worker, through the call the host provides for it.

## Parallel work

- Split CPU work over independent items with `std::for_each(std::execution::par, ...)` or a pool the host already runs.
- Each item writes only its own slot of a result vector. Combine the slots on one thread after the loop.
- A parallel loop never calls a port. A port call stays on the thread that owns the port.

## Testing

- Test the decision on one thread. That test runs in the plain suite.
- Test the handoff with a fake host that calls back from a second thread. Run it under the `tsan` preset from {{ skill_link("cpp-cmake") }}.
- A test that waits uses the condition the code waits on, with a timeout that fails the test. A `sleep` in a test hides the race it is meant to show.

## Closing check

```bash
cmake --workflow --preset tsan
```

ThreadSanitizer reports no race and every test passes. Then run the closing commands in {{ skill_link("cpp") }}.
