---
name: gradle-daemons-fill-ram-with-parallel-agent-builds
description: "Parallel agent builds across Gradle repos start one Gradle + Kotlin daemon pair each and keep the heap for hours; 32 GB fills and systemd-oomd kills the tmux pane. Fix: idle timeout, in-process Kotlin, heap cap, workers.max."
type: reference
tags: [gradle, kotlin, build, oom, memory, systemd-oomd, tmux, subagents, linux, omarchy]
status: active
date: 2026-12-16
---

# Gradle daemons fill RAM during parallel agent builds

**Symptom:** a tmux pane running a Claude session dies while you are away ("killed when idle"). The journal shows `systemd-oomd killed some process(es)` for a `tmux-spawn-*.scope`, and the scope summary reports about 1 h of CPU over about 1 h wall time and a 25 GB memory peak with 6 GB of swap. The kernel OOM killer never ran. On Omarchy, oomd watches `app.slice` and kills a whole scope when swap use is over 90% (`/etc/systemd/oomd.conf.d/10-omarchy.conf`). Each tmux pane is its own scope, so the pane and everything it started dies together.

**Cause:** subagents that build several Gradle repos at the same time. Gradle reuses a daemon only if it is idle and matches the Gradle version, the JDK and the jvmargs. Repos on different wrapper versions and toolchains, or concurrent builds, each start a new Gradle daemon, and each Gradle daemon starts a Kotlin compile daemon. Measured: 3 Gradle daemons at `-Xmx4096m` plus 3 Kotlin daemons at `-Xmx3072M` held 13.8 GB of RSS 3 minutes after a session resumed, and 25 GB before the kills. A JVM grows its heap to `-Xmx` and seldom returns it (ParallelGC almost never), and the Gradle daemon idle timeout defaults to 3 h. All of these processes are children of the pane, so they count against its scope. The Testcontainers containers stop 10-20 s after the kill because their JVM died. That is a useful sign when you read the journal.

**How to diagnose:**
- `journalctl --user -b -g 'tmux-spawn|oom'`, plus `journalctl -u systemd-oomd` for the "Marked ... for killing" line with memory and swap figures.
- `find ~/.gradle/daemon -name 'daemon-*.out.log' -newermt <pane start> ! -newermt <kill>` shows which daemons lived in the window. Their last write lands seconds before the kill. The header shows the JDK and jvmargs.
- `ps -eo pid,rss,etime,args | grep -E '[G]radleDaemon|[K]otlinCompileDaemon'` shows the live cost.
- A 30 s per-scope watcher (`~/.local/bin/tmux-memwatch`, a systemd user timer, log at `~/.local/state/tmux-memwatch/memwatch.log`) names the top RSS processes in each pane scope, so the next kill is attributable.

**Fix (applied 2026-12-16, Linux machine, 32 GB, 20 cores), in `~/.gradle/gradle.properties`** (user-home properties override project `gradle.properties`):

```properties
org.gradle.jvmargs=-Xmx4g -XX:+UseParallelGC
org.gradle.daemon.idletimeout=900000
org.gradle.workers.max=8
kotlin.compiler.execution.strategy=in-process
```

- `idletimeout` (15 min) releases memory soon after the agents stop. This fixes the "holds memory while I am away" part.
- `in-process` removes the separate Kotlin daemons: one JVM per build, not two. Clean builds can be slower.
- `workers.max=8` limits the parallel tasks and test forks per build (`maxParallelForks` is capped by it). The default is the core count, 20.
- A running daemon keeps its old settings, and a daemon with different jvmargs is not reused. After a change, stop all daemons (`pkill -f GradleDaemon; pkill -f KotlinCompileDaemon`), or the next build adds new ones beside the old ones.

**Limits:** about 5 GB of RSS per build that runs at the same time (4 GB heap + about 1 GB native). Three parallel builds use about 15 GB; five or more can still fill 32 GB. The next guard is to limit how many subagents build at the same time.

**Heap size:** with `in-process`, the Kotlin compiler shares the Gradle daemon heap. The heap started at 3 GB and was raised to 4 GB the same day, because [[2026-09-05-kotlin-daemon-oom-global-gradle-props]] records multi-module compiles that needed a 4 GB Kotlin daemon heap. If a build still fails with `Java heap space` or `GC overhead limit exceeded`, raise `org.gradle.jvmargs` again. `kotlin.daemon.jvmargs` has no effect in-process.

## Related

- [[2026-09-05-kotlin-daemon-oom-global-gradle-props]]
- [[gradle-keep-incremental-builds]]
- [[verify-before-claiming-pass]]
