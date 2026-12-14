#pragma once
// Crash-diagnosis instrumentation, added 2026-08-03 on top of clean 2.1.1.
//
// Why it exists: five sessions of crash reports had been argued without anyone ever MEASURING the
// thing under argument. Report 19 is the example - a whole theory ("map opens accumulate until the
// GFx allocator refuses") rested on a correlation, and could not be tested because there was no
// instrument, while the crash that actually killed the process was never recorded at all: the flat
// twelve-record budget in the crash logger had already been spent on a handled fault.
//
// Everything here reads and logs, or records state for the crash writer to print. Nothing changes
// what the mod does.
//
// `debug_logging` gates only the two sampling probes, and only because they cost time - never
// because they alter behaviour. The counters are plain stores of numbers the code already has and
// are ALWAYS on, because the crash writer needs them exactly in the runs where nobody thought to
// switch diagnostics on beforehand.
//
// What each probe decides:
//   memory()    - does anything actually accumulate per map open? A commit charge climbing by tens
//                 of MB per open says yes and gives the slope; a flat one ends the leak theory.
//   survivors() - do an abandoned generation's children still exist once the next generation is
//                 built? That settles both "is the leak real" and "would releasing them be a write
//                 into memory the engine has already taken back".
#include <cstddef>
#include <cstdint>
#include <string>

// windows.h types, named here without pulling the header in.
struct _EXCEPTION_RECORD;
struct _CONTEXT;

namespace goblin::crashdiag
{
    // ── live state, read by the crash writer ────────────────────────────────────────────────────
    // Plain atomics, so a handler on another thread can read them without a lock and without
    // trusting any of our containers to still be intact.
    void note_map_open_completed(int layer, uint32_t created, uint32_t failed, uint32_t tracked);
    void note_map_closed(uint32_t tracked);
    void note_generation(uint64_t parent, uint64_t wrapper);

    // Called from the top of each thread we start. The crash record can then say whether the
    // thread that died was one of ours or the game's - a question report 33 answered only after a
    // full .pdata unwind of the dump, and a Proton player has no dump to unwind. Eight slots is
    // more than the mod ever runs; an overflow simply stops registering, it never reallocates.
    void note_own_thread();

    // One "[state] k=v ..." line into a caller-supplied buffer. No heap, no CRT, safe to call from
    // an exception handler. Returns bytes written.
    int format_state(char *buf, int cap);

    // ── which game build we are running in ──────────────────────────────────────────────────────
    // Report 33 cost a dump read just to learn that it was exe 2.6.2.0: our own log said nothing
    // about the game at all, and the reporter had trimmed the [SESSION] banner away, so even the
    // mod build was unknown from the log alone. Resolved ONCE on a normal thread at init and only
    // read afterwards, so the crash writer formats cached numbers and never touches the PE image
    // or a resource inside a handler.
    //
    // FileVersion is not enough on its own: a downpatched or repacked exe reports the same string
    // as the stock one. SizeOfImage and TimeDateStamp are what actually identify a build - they
    // are the pair the anchor resolver's behaviour follows.
    void resolve_game_build();
    uint64_t game_version();    // ms<<32 | ls, i.e. 2.6.2.0 -> 0x0002000600020000; 0 = unknown
    uint32_t game_image_size(); // SizeOfImage of the running exe
    uint32_t game_timestamp();  // its PE TimeDateStamp

    // One "  [env] ..." line: this mod's version/profile/commit and the game build above. No heap,
    // no CRT, safe from an exception handler. Written into EVERY crash record on purpose - reports
    // arrive hand-trimmed to the interesting record, and a record that cannot say which two
    // binaries produced it is not actionable. Returns bytes written.
    int format_env(char *buf, int cap);

    // ── what else is loaded ─────────────────────────────────────────────────────────────────────
    // Every module in the process except the system ones: name, version, base, size. Reports 12,
    // 22, 28 and 33 all needed this and all of them had to get it out of a minidump - and a Proton
    // player has no minidump at all, which is the reason the crash logger exists in the first
    // place. Called from an ORDINARY thread (it allocates and formats freely); nothing new runs
    // inside the exception handler.
    //
    // Called twice per session by design: once at init, so a crash in the first seconds still has
    // it, and once about half a minute in, when the frame-generation overlays and the other
    // mod-loader DLLs have finished arriving. The second pass writes nothing if the count has not
    // changed. `tag` names the pass.
    void log_modules(const char *tag);

    // The crash file is dllmain's private handle, so the inventory is handed back through this
    // instead of being duplicated there. Raw bytes, appended verbatim.
    using RawSink = void (*)(const char *, int);
    void set_raw_sink(RawSink sink);

    // ── what surrounds a fault ──────────────────────────────────────────────────────────────────
    // Two Proton reports on exe 2.2.0 (2026-11-29 under ME2, 2026-12-01 under me3) died the same
    // way in two different allocators: a 64-bit address stored inside the allocator's own
    // bookkeeping had its upper half zeroed, and the next allocation or release walked into it.
    // The records named the victim and nothing else - the bytes around it, which are what would
    // say whose object sat next to it, were never written anywhere, and a Proton player has no
    // minidump (dbghelp faults under Wine, `[dump] rc=4`).
    //
    // write_neighbourhood() appends that context to a record: for an address that fits in 32 bits,
    // the address it most likely was (upper half taken from a register that shares its lower half)
    // and the memory there; for a fault inside the game's own heap release routine, the block
    // header decoded and the block in front of it; and 0x80 bytes around every register that leads
    // into heap or module data. Every qword that is a class's table in eldenring.exe, or leads to
    // an object starting with one, is named from the game's RTTI. Once per fault, heap-free, every
    // read checked and guarded, so it can run inside the vectored handler on a fault the game
    // later handles.
    //
    // resolve_heap_release_range() finds that routine (a 2.2.0..2.7.x-stable signature) and must
    // run on an ordinary thread after modutils::initialize; without it only the routine-specific
    // decode is missing.
    void resolve_heap_release_range();
    void write_neighbourhood(const ::_EXCEPTION_RECORD *rec, const ::_CONTEXT *ctx);

    // ── probe 1: does anything accumulate? ──────────────────────────────────────────────────────
    // Commit charge and working set for this process; `tag` names the moment ("open" / "close").
    // Resolved through K32GetProcessMemoryInfo so the import table does not change. debug_logging.
    void memory(const char *tag, uint32_t tracked);

    // ── probe 3: the Scaleform arena, the thing that actually runs out ──────────────────────────
    // Measured in the 11.84 GB full-memory dump: every Scaleform allocation in the process comes
    // out of ONE pre-committed region of 167,770,368 bytes (160.00 MiB) at 0x7FF38C0E0000. That is
    // why probe 1 was the wrong instrument - the region is committed up front, so filling it never
    // moves the process's commit charge, and a flat commit graph was read as "nothing accumulates"
    // when the arena was in fact 82.15% full with seven abandoned marker generations in it.
    //
    // When the arena cannot satisfy a request it returns 0, and the engine stores that 0 without
    // checking: two independent sites did exactly that within one second. The Scaleform "limit" is
    // not involved - its handler overwrites its own answer and lets the allocation through.
    //
    // So this is the number that decides whether the close-time release actually WORKS: `free` must
    // stop falling across opens. Read-only, resolved once, and silently disabled if the layout does
    // not validate. debug_logging.
    void arena(const char *tag);

    // ── probe 2: do abandoned children survive their generation? ────────────────────────────────
    // Called as a generation is thrown away: keeps a spread sample of its child addresses and the
    // vtable they are supposed to carry. A copy of numbers we already hold. debug_logging.
    // `total` is the generation's real size (the sample is at most 16 of it) and `site` names the
    // reset path that abandoned it - the graveyard's "0 destroyed, 7136 refused" says the children
    // are not always in the state the 2.1.1 sample found, and the caller is the obvious suspect.
    void sample_generation(uint64_t child_vtable, const uintptr_t *children, size_t count,
                           size_t total, const char *site);

    // Called once the NEXT generation is fully built, i.e. after the old movie has certainly been
    // torn down: re-reads the sampled addresses and reports per address whether the page is still
    // committed, whether the first qword is still that vtable, and what the reference count reads.
    // Read-only and SEH-guarded throughout. debug_logging.
    void probe_survivors();

    // ---- first-chance fault counter -------------------------------------------------------
    // How many first-chance exceptions does OUR OWN code raise, and from where?
    //
    // A raw `__try` around a read that faults does not "swallow" anything: the fault is a real
    // first-chance exception, published to every vectored handler in the process before our
    // __except ever sees it. That is the whole reason goblin_safemem exists. But 130+ raw __try
    // sites remain, and NOTHING has ever counted what they emit - so when a frame-generation
    // overlay installs a filter that runs dbghelp on every first-chance exception, a read loop of
    // ours turns into a stall nobody can attribute.
    //
    // This is that missing instrument: a vectored handler registered FIRST that only counts, and
    // always returns EXCEPTION_CONTINUE_SEARCH, so the behaviour of every existing handler is
    // unchanged. It attributes a fault to us when the faulting instruction lies inside our module.
    void arm_fault_counter();
    // Faults raised from inside our module since the last call, plus the busiest faulting sites as
    // module-relative addresses. Empty string when there were none. Clears the window.
    std::string fault_report();
}
