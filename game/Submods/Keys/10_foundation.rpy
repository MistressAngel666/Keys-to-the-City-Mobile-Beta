# KTTC 1.5E integration candidate. Do not install into personal MAS.
# Native values are small, plain data. Never clear legacy state.
default persistent._kttc_binding = None
default persistent._kttc_state = None
# 666666666666
init -10 python in kttc_core:
    import datetime
    import os
    import renpy
    import store
    import kttc_foundation_runtime as runtime
    import store.kttc_segmented as segmented
    import kttc_progression_proposal as progression

    # Persistent is loaded before init. Capture only; no storage I/O.
    runtime.capture(store.persistent)

    def _masl_base():
        if not renpy.android:
            return None
        app_base = os.environ.get("ANDROID_MASBASE")
        if not app_base or not os.path.isabs(app_base):
            return None
        basedir = os.path.realpath(renpy.config.basedir)
        if (os.path.basename(basedir) == "monikaafterstory-masl-edition"
                and os.path.realpath(app_base) == basedir):
            return basedir
        return None

    def _has_history(parent):
        storage = segmented.storage
        return any(storage._kind(os.path.join(parent, name)) != "missing"
                   for name in (storage.DIRECTORY, storage.CHECKPOINT_DIRECTORY))

    def _parent():
        savedir = renpy.config.savedir
        basedir = _masl_base()
        if basedir is None:
            return savedir
        if not savedir or not os.path.isabs(savedir):
            return None

        # MASL may save to emulated storage, which cannot publish hard links.
        # Keep the native persistent in its configured location.
        savedir = os.path.realpath(savedir)
        if savedir == basedir:
            return basedir
        try:
            private_history = _has_history(basedir)
            private_saves = os.path.join(basedir, "saves")
            if _has_history(private_saves):
                # Keep history already stored in MASL's private save folder.
                return None if private_history else private_saves
            if not private_history and _has_history(savedir):
                # Preserve evidence from an older install for offline review.
                return None
        except OSError:
            return None
        return basedir

    def _unfinished_setup(parent):
        """True when a first setup stopped before saving any KTTC progress."""
        storage = segmented.storage
        found = False

        def stop(error):
            raise error

        for name in (storage.DIRECTORY, storage.CHECKPOINT_DIRECTORY):
            top = os.path.join(parent, name)
            kind = storage._kind(top)
            if kind == "missing":
                continue
            if kind != "directory":
                return False
            found = True
            for folder, folders, files in os.walk(top, onerror=stop):
                if any(name not in (segmented.PENDING, segmented.FORMAT) for name in files):
                    return False
                if any(storage._kind(os.path.join(folder, name)) != "directory"
                       or not (name == storage.LOCK or name.startswith("segment-"))
                       for name in folders):
                    return False
        return found

    def _set_aside_unfinished_setup():
        """Move, never delete, what a failed first setup left behind.
        The desktop release or Beta 2 can leave this on a phone, and it would
        block every later setup. A saved revision or link is never touched.
        """
        basedir = _masl_base()
        if (basedir is None or runtime.cached_status() != "captured"
                or store.persistent._kttc_binding is not None
                or store.persistent._kttc_state is not None):
            return
        storage = segmented.storage
        log = store.mas_submod_utils.submod_log
        for parent in sorted(set((basedir, os.path.join(basedir, "saves"),
                                  os.path.realpath(renpy.config.savedir)))):
            try:
                if storage._kind(parent) != "directory" or not _unfinished_setup(parent):
                    continue
                aside = os.path.join(parent, "KTTC-unfinished-setup-"
                                     + datetime.datetime.utcnow().strftime("%Y%m%d-%H%M%S-%f"))
                os.mkdir(aside, 0o700)
                for name in (storage.DIRECTORY, storage.CHECKPOINT_DIRECTORY):
                    if storage._kind(os.path.join(parent, name)) != "missing":
                        os.rename(os.path.join(parent, name), os.path.join(aside, name))
                log.info("KTTC: Moved an unfinished first setup to " + os.path.basename(aside) + ".")
            except Exception:
                log.warning("KTTC: Could not move an unfinished first setup.", exc_info=True)

    def state_status():
        status, record, detail = runtime.read(store.persistent, _parent())
        return "active" if status == "read_ok" else status

    def is_active():
        return state_status() == "active"

    def _enroll(migrate=False):
        status, record, detail = runtime.enroll(store.persistent, _parent(), migrate=migrate)
        if status == "suspended":
            store.mas_submod_utils.submod_log.warning("KTTC: " + detail)
        return status == "pending_restart"

    def activate():
        return _enroll()

    def migrate_legacy():
        return _enroll(migrate=True)
    # 666
    def activated_at():
        status, record, detail = runtime.read(store.persistent, _parent())
        if status != "read_ok":
            return None
        return datetime.datetime.strptime(record["activated_at_utc"], "%Y-%m-%dT%H:%M:%S.%fZ")

    def elapsed_seconds():
        stamp = activated_at()
        if stamp is None:
            return None
        now = datetime.datetime.utcnow()
        if now < stamp:
            return None
        return int((now - stamp).total_seconds())

    def elapsed_days():
        seconds = elapsed_seconds()
        return None if seconds is None else seconds // 86400

    def diagnostic_report():
        parent = _parent()
        status, detail = runtime.diagnostic(store.persistent, parent)
        if _masl_base() is not None:
            if parent is None:
                return status, "KTTC: Could not verify the Android history location. Keep your saves and history together for review."
            if detail.endswith("timeline_older"):
                return status, "KTTC: This MAS save is newer than KTTC's history. Restore the MASL backup and the exported saves you made together."
        return status, detail

    def read_state():
        # A detached state and its exact source checkpoint, not a saved authority.
        status, record, detail = runtime.read(store.persistent, _parent())
        if status != "read_ok":
            return status, None, detail
        return "read_ok", {
            "state": segmented.storage._snapshot(record.get("state", {})),
            "checkpoint": segmented._checkpoint(record)
        }, detail

    def preview_time_step(observed_utc, step_seconds):
        # Read the time cursor and its checkpoint from the same authorized revision.
        status, snapshot, detail = read_state()
        if status != "read_ok":
            return status, None, detail
        status, proposal = progression.propose_time_step(
            snapshot["state"].get("progression_cursor_utc"), observed_utc, step_seconds)
        if status == "proposal_ready":
            proposal["expected_checkpoint"] = snapshot["checkpoint"]
        return status, proposal, ""

    def check_time_checkpoint(expected_checkpoint):
        """Compare the proposal's source checkpoint with a fresh authorized read."""
        if not segmented.storage.valid_checkpoint(expected_checkpoint, segmented.MAX_REVISIONS):
            return "invalid_checkpoint", None, "A valid proposal checkpoint is required."
        status, snapshot, detail = read_state()
        if status != "read_ok":
            return status, None, detail
        if snapshot["checkpoint"] != expected_checkpoint:
            return "stale_proposal", None, "The KTTC checkpoint changed."
        return "proposal_current", None, ""

    def commit_state(expected_checkpoint, state):
        status, record, detail = runtime.commit(
            store.persistent, _parent(), expected_checkpoint, state)
        if status != "committed":
            return status, None, detail
        return status, segmented._checkpoint(record), detail

    def recovery_available():
        return runtime.recovery_available()

    def capture_recovery_archive():
        _set_aside_unfinished_setup()
        runtime.capture_recovery_archive(store.persistent, _parent())
    # 6
    def review_history_recovery():
        return runtime.review_history_recovery(store.persistent, _parent())

    def prepare_history_recovery():
        return runtime.prepare_history_recovery(store.persistent, _parent())

    def approve_history_recovery(approval_token):
        return runtime.approve_history_recovery(store.persistent, _parent(), approval_token)

    def revoke_after_load():
        runtime.revoke_after_load()

# Append KTTC's callbacks without replacing the engine's callbacks.
init 12 python:
    if kttc_core.capture_recovery_archive not in config.start_callbacks:
        config.start_callbacks.append(kttc_core.capture_recovery_archive)
    if kttc_core.revoke_after_load not in config.after_load_callbacks:
        config.after_load_callbacks.append(kttc_core.revoke_after_load)
