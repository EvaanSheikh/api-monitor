import React, { useEffect, useId, useRef, useState } from "react";
import { formatIntervalSeconds, validateMonitorUrlClient } from "../lib/format";
import type { HttpMethod, MonitorPayload, MonitorResponse } from "../lib/types";

interface MonitorFormModalProps {
  open: boolean;
  mode: "create" | "edit";
  initialMonitor?: MonitorResponse | null;
  onClose: () => void;
  onSubmit: (payload: MonitorPayload) => Promise<void>;
}

interface FieldErrors {
  name?: string;
  url?: string;
  interval?: string;
  timeout?: string;
  statusCode?: string;
}

const INTERVAL_PRESETS = [
  { label: "1 min", seconds: 60 },
  { label: "5 min", seconds: 300 },
  { label: "15 min", seconds: 900 },
  { label: "1 hour", seconds: 3600 },
];

function MonitorFormBody({
  mode,
  initialMonitor,
  titleId,
  submitting,
  setSubmitting,
  onClose,
  onSubmit,
}: {
  mode: "create" | "edit";
  initialMonitor?: MonitorResponse | null;
  titleId: string;
  submitting: boolean;
  setSubmitting: (busy: boolean) => void;
  onClose: () => void;
  onSubmit: (payload: MonitorPayload) => Promise<void>;
}) {
  const nameId = useId();
  const urlId = useId();
  const urlHintId = useId();
  const intervalId = useId();
  const timeoutId = useId();
  const expectedStatusId = useId();

  const [name, setName] = useState(
    mode === "edit" && initialMonitor ? initialMonitor.name : "",
  );
  const [url, setUrl] = useState(
    mode === "edit" && initialMonitor ? initialMonitor.url : "",
  );
  const [method, setMethod] = useState<HttpMethod>(
    mode === "edit" &&
      initialMonitor &&
      initialMonitor.method.toUpperCase() === "HEAD"
      ? "HEAD"
      : "GET",
  );
  const [intervalSeconds, setIntervalSeconds] = useState(
    mode === "edit" && initialMonitor
      ? String(initialMonitor.interval_seconds)
      : "60",
  );
  const [timeoutSeconds, setTimeoutSeconds] = useState(
    mode === "edit" && initialMonitor
      ? String(initialMonitor.timeout_seconds)
      : "5",
  );
  const [expectedStatusCode, setExpectedStatusCode] = useState(
    mode === "edit" && initialMonitor
      ? String(initialMonitor.expected_status_code)
      : "200",
  );
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [submitError, setSubmitError] = useState<string | null>(null);

  function validate(): { valid: boolean; payload?: MonitorPayload } {
    const errors: FieldErrors = {};
    const trimmedName = name.trim();
    const trimmedUrl = url.trim();

    if (!trimmedName || trimmedName.length > 120) {
      errors.name = "Monitor name must be between 1 and 120 characters.";
    }

    const urlIssue = validateMonitorUrlClient(trimmedUrl);
    if (urlIssue) {
      errors.url = urlIssue;
    }

    const parsedInterval = Number(intervalSeconds);
    if (
      !Number.isInteger(parsedInterval) ||
      parsedInterval < 60 ||
      parsedInterval > 86400
    ) {
      errors.interval =
        "Interval must be a whole number from 60 to 86400 seconds.";
    }

    const parsedTimeout = Number(timeoutSeconds);
    if (
      !Number.isInteger(parsedTimeout) ||
      parsedTimeout < 1 ||
      parsedTimeout > 60
    ) {
      errors.timeout = "Timeout must be a whole number from 1 to 60 seconds.";
    }

    const parsedStatus = Number(expectedStatusCode);
    if (
      !Number.isInteger(parsedStatus) ||
      parsedStatus < 100 ||
      parsedStatus > 599
    ) {
      errors.statusCode = "Expected status code must be between 100 and 599.";
    }

    setFieldErrors(errors);
    if (Object.keys(errors).length > 0) {
      return { valid: false };
    }

    return {
      valid: true,
      payload: {
        name: trimmedName,
        url: trimmedUrl,
        method,
        interval_seconds: parsedInterval,
        timeout_seconds: parsedTimeout,
        expected_status_code: parsedStatus,
      },
    };
  }

  async function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (submitting) return;

    setSubmitError(null);
    const { valid, payload } = validate();
    if (!valid || !payload) return;

    setSubmitting(true);
    try {
      await onSubmit(payload);
      onClose();
    } catch (err) {
      setSubmitError(
        err instanceof Error ? err.message : "Failed to save monitor.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  const parsedIntervalPreview = Number(intervalSeconds);

  return (
    <div className="dialog-card">
      <header className="dialog-header">
        <div>
          <h1 id={titleId}>
            {mode === "edit" ? "Edit monitor" : "Create monitor"}
          </h1>
          <p className="dialog-subtitle">
            {mode === "edit"
              ? "Material configuration updates increment config version and scope incident evaluation."
              : "Configure a public HTTP/HTTPS probe target."}
          </p>
        </div>
        <button
          type="button"
          className="icon-button dialog-close"
          onClick={onClose}
          disabled={submitting}
          aria-label="Close monitor dialog"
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

      <form onSubmit={handleSubmit} className="dialog-form" noValidate>
        <div className="field-group">
          <label htmlFor={nameId}>
            Monitor name <span aria-hidden="true">*</span>
          </label>
          <input
            id={nameId}
            name="name"
            type="text"
            autoFocus
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              if (fieldErrors.name) {
                setFieldErrors((prev) => ({ ...prev, name: undefined }));
              }
            }}
            aria-invalid={Boolean(fieldErrors.name) || undefined}
            aria-describedby={fieldErrors.name ? `${nameId}-err` : undefined}
            placeholder="Payments Gateway Health"
            maxLength={120}
            required
          />
          {fieldErrors.name && (
            <span id={`${nameId}-err`} className="field-error">
              {fieldErrors.name}
            </span>
          )}
        </div>

        <div className="field-group">
          <label htmlFor={urlId}>
            Target URL <span aria-hidden="true">*</span>
          </label>
          <span id={urlHintId} className="field-hint">
            Public http:// or https:// endpoint (no localhost, private IPs, or
            embedded credentials).
          </span>
          <input
            id={urlId}
            name="url"
            type="url"
            value={url}
            onChange={(e) => {
              setUrl(e.target.value);
              if (fieldErrors.url) {
                setFieldErrors((prev) => ({ ...prev, url: undefined }));
              }
            }}
            autoCorrect="off"
            autoCapitalize="none"
            spellCheck={false}
            aria-invalid={Boolean(fieldErrors.url) || undefined}
            aria-describedby={
              fieldErrors.url ? `${urlHintId} ${urlId}-err` : urlHintId
            }
            placeholder="https://api.example.com/health"
            required
          />
          {fieldErrors.url && (
            <span id={`${urlId}-err`} className="field-error">
              {fieldErrors.url}
            </span>
          )}
        </div>

        <fieldset className="method-fieldset">
          <legend>HTTP Method</legend>
          <div className="radio-pill-group">
            {(["GET", "HEAD"] as const).map((option) => (
              <label
                key={option}
                className={`radio-pill ${method === option ? "selected" : ""}`}
              >
                <input
                  type="radio"
                  name="method"
                  value={option}
                  checked={method === option}
                  onChange={() => setMethod(option)}
                />
                <span>{option}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <div className="form-grid-3">
          <div className="field-group">
            <label htmlFor={intervalId}>
              Interval (sec) <span aria-hidden="true">*</span>
            </label>
            <input
              id={intervalId}
              name="interval_seconds"
              type="number"
              inputMode="numeric"
              min={60}
              max={86400}
              step={1}
              value={intervalSeconds}
              onChange={(e) => {
                setIntervalSeconds(e.target.value);
                if (fieldErrors.interval) {
                  setFieldErrors((prev) => ({
                    ...prev,
                    interval: undefined,
                  }));
                }
              }}
              aria-invalid={Boolean(fieldErrors.interval) || undefined}
              aria-describedby={`${intervalId}-hint`}
              required
            />
            <span id={`${intervalId}-hint`} className="field-hint">
              {Number.isFinite(parsedIntervalPreview) &&
              parsedIntervalPreview >= 60
                ? `Checks every ${formatIntervalSeconds(parsedIntervalPreview)}`
                : "60 to 86400s"}
            </span>
            {fieldErrors.interval && (
              <span className="field-error">{fieldErrors.interval}</span>
            )}
          </div>

          <div className="field-group">
            <label htmlFor={timeoutId}>
              Timeout (sec) <span aria-hidden="true">*</span>
            </label>
            <input
              id={timeoutId}
              name="timeout_seconds"
              type="number"
              inputMode="numeric"
              min={1}
              max={60}
              step={1}
              value={timeoutSeconds}
              onChange={(e) => {
                setTimeoutSeconds(e.target.value);
                if (fieldErrors.timeout) {
                  setFieldErrors((prev) => ({ ...prev, timeout: undefined }));
                }
              }}
              aria-invalid={Boolean(fieldErrors.timeout) || undefined}
              required
            />
            <span className="field-hint">1 to 60s</span>
            {fieldErrors.timeout && (
              <span className="field-error">{fieldErrors.timeout}</span>
            )}
          </div>

          <div className="field-group">
            <label htmlFor={expectedStatusId}>
              Expected Status <span aria-hidden="true">*</span>
            </label>
            <input
              id={expectedStatusId}
              name="expected_status_code"
              type="number"
              inputMode="numeric"
              min={100}
              max={599}
              step={1}
              value={expectedStatusCode}
              onChange={(e) => {
                setExpectedStatusCode(e.target.value);
                if (fieldErrors.statusCode) {
                  setFieldErrors((prev) => ({
                    ...prev,
                    statusCode: undefined,
                  }));
                }
              }}
              aria-invalid={Boolean(fieldErrors.statusCode) || undefined}
              required
            />
            <span className="field-hint">100 to 599</span>
            {fieldErrors.statusCode && (
              <span className="field-error">{fieldErrors.statusCode}</span>
            )}
          </div>
        </div>

        <div className="preset-row" aria-label="Quick interval presets">
          <span className="field-hint">Presets:</span>
          {INTERVAL_PRESETS.map((preset) => (
            <button
              key={preset.seconds}
              type="button"
              className={`ghost-chip ${Number(intervalSeconds) === preset.seconds ? "active" : ""}`}
              onClick={() => {
                setIntervalSeconds(String(preset.seconds));
                setFieldErrors((prev) => ({ ...prev, interval: undefined }));
              }}
            >
              {preset.label}
            </button>
          ))}
        </div>

        {submitError && (
          <div className="inline-banner danger" role="alert">
            {submitError}
          </div>
        )}

        <footer className="dialog-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={onClose}
            disabled={submitting}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="primary-button"
            disabled={submitting}
          >
            {submitting
              ? mode === "edit"
                ? "Saving changes..."
                : "Creating..."
              : mode === "edit"
                ? "Save changes"
                : "Create monitor"}
          </button>
        </footer>
      </form>
    </div>
  );
}

export function MonitorFormModal({
  open,
  mode,
  initialMonitor,
  onClose,
  onSubmit,
}: MonitorFormModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [submitting, setSubmitting] = useState(false);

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
      className="pw-dialog"
      aria-labelledby={titleId}
      onClose={handleNativeClose}
      onCancel={handleCancelEvent}
    >
      {open && (
        <MonitorFormBody
          key={`${mode}-${initialMonitor?.id ?? "new"}-${initialMonitor?.config_version ?? 0}`}
          mode={mode}
          initialMonitor={initialMonitor}
          titleId={titleId}
          submitting={submitting}
          setSubmitting={setSubmitting}
          onClose={onClose}
          onSubmit={onSubmit}
        />
      )}
    </dialog>
  );
}
