import React, { useEffect, useId, useRef, useState } from "react";
import type { MonitorResponse } from "../lib/types";

interface DeleteMonitorModalProps {
  monitor: MonitorResponse | null;
  onClose: () => void;
  onConfirm: (monitorId: string) => Promise<void>;
}

function DeleteMonitorBody({
  monitor,
  titleId,
  descId,
  submitting,
  setSubmitting,
  onClose,
  onConfirm,
}: {
  monitor: MonitorResponse;
  titleId: string;
  descId: string;
  submitting: boolean;
  setSubmitting: (busy: boolean) => void;
  onClose: () => void;
  onConfirm: (monitorId: string) => Promise<void>;
}) {
  const [error, setError] = useState<string | null>(null);

  async function handleConfirmDelete() {
    if (submitting) return;
    setError(null);
    setSubmitting(true);
    try {
      await onConfirm(monitor.id);
      onClose();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to delete monitor.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="dialog-card">
      <header className="dialog-header">
        <h1 id={titleId}>Delete monitor?</h1>
        <button
          type="button"
          className="icon-button dialog-close"
          onClick={onClose}
          disabled={submitting}
          aria-label="Close delete confirmation"
        >
          <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="M18 6 6 18M6 6l12 12"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            />
          </svg>
        </button>
      </header>

      <p id={descId} className="dialog-body-copy">
        You are about to permanently delete <strong>{monitor.name}</strong> (
        <code>{monitor.url}</code>). Scheduled checks will stop and its
        execution history, incidents, and analytics snapshots will be removed.
        This action cannot be undone.
      </p>

      {error && (
        <div className="inline-banner danger" role="alert">
          {error}
        </div>
      )}

      <footer className="dialog-actions">
        <button
          type="button"
          className="secondary-button"
          autoFocus
          onClick={onClose}
          disabled={submitting}
        >
          Cancel
        </button>
        <button
          type="button"
          className="danger-button"
          onClick={handleConfirmDelete}
          disabled={submitting}
        >
          {submitting ? "Deleting..." : "Delete monitor"}
        </button>
      </footer>
    </div>
  );
}

export function DeleteMonitorModal({
  monitor,
  onClose,
  onConfirm,
}: DeleteMonitorModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const descId = useId();
  const [submitting, setSubmitting] = useState(false);

  const open = monitor !== null;

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (open && !dialog.open) {
      dialog.returnValue = "";
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
      dialog.returnValue = "";
    }
  }, [open]);

  function handleNativeClose() {
    const dialog = dialogRef.current;
    if (dialog) {
      dialog.returnValue = "";
    }
    if (!submitting) {
      onClose();
    }
  }

  function handleCancelEvent(e: React.SyntheticEvent<HTMLDialogElement>) {
    if (submitting) {
      e.preventDefault();
    }
  }

  return (
    <dialog
      ref={dialogRef}
      className="pw-dialog pw-dialog-sm"
      aria-labelledby={titleId}
      aria-describedby={descId}
      onClose={handleNativeClose}
      onCancel={handleCancelEvent}
    >
      {monitor && (
        <DeleteMonitorBody
          key={monitor.id}
          monitor={monitor}
          titleId={titleId}
          descId={descId}
          submitting={submitting}
          setSubmitting={setSubmitting}
          onClose={onClose}
          onConfirm={onConfirm}
        />
      )}
    </dialog>
  );
}
