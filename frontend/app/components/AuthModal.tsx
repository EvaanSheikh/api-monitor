import React, { useId, useState } from "react";
import { login, register } from "../lib/api";

interface AuthScreenProps {
  onSuccess: () => Promise<void> | void;
  sessionNotice?: string | null;
}

export function AuthScreen({ onSuccess, sessionNotice }: AuthScreenProps) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [workspaceName, setWorkspaceName] = useState("My Workspace");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const emailId = useId();
  const passwordId = useId();
  const passwordHintId = useId();
  const workspaceId = useId();

  async function handleSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (submitting) return;

    const trimmedEmail = email.trim();
    const trimmedWorkspace = workspaceName.trim();

    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setError("Enter a valid email address.");
      return;
    }
    if (mode === "register") {
      if (password.length < 12) {
        setError("Password must be at least 12 characters long.");
        return;
      }
      if (!trimmedWorkspace) {
        setError("Workspace name is required.");
        return;
      }
    } else if (!password) {
      setError("Password is required.");
      return;
    }

    setError(null);
    setSubmitting(true);
    try {
      await (mode === "login"
        ? login(trimmedEmail, password)
        : register(trimmedEmail, password, trimmedWorkspace));
      await onSuccess();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-card" aria-labelledby="auth-heading">
        <div className="auth-brand">
          <span className="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" fill="none">
              <path
                d="M3 12h4l2.5-6 4 12 2.5-6h5"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>
          <span>PulseWatch</span>
        </div>

        <header className="auth-header">
          <h1 id="auth-heading">
            {mode === "login" ? "Sign in to PulseWatch" : "Create your workspace"}
          </h1>
          <p>
            {mode === "login"
              ? "Access your API monitors, incident timelines, and anomaly diagnostics."
              : "Set up an isolated monitoring workspace backed by real-time checks."}
          </p>
        </header>

        {sessionNotice && (
          <div className="inline-banner warning" role="status">
            {sessionNotice}
          </div>
        )}

        <form onSubmit={handleSubmit} noValidate>
          {mode === "register" && (
            <div className="field-group">
              <label htmlFor={workspaceId}>
                Workspace name <span aria-hidden="true">*</span>
              </label>
              <input
                id={workspaceId}
                name="workspace_name"
                type="text"
                value={workspaceName}
                onChange={(e) => {
                  setWorkspaceName(e.target.value);
                  if (error) setError(null);
                }}
                maxLength={120}
                required
                placeholder="Production APIs"
              />
            </div>
          )}

          <div className="field-group">
            <label htmlFor={emailId}>
              Email address <span aria-hidden="true">*</span>
            </label>
            <input
              id={emailId}
              name="email"
              type="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (error) setError(null);
              }}
              autoComplete="email"
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
              required
              placeholder="you@company.com"
            />
          </div>

          <div className="field-group">
            <div className="label-row">
              <label htmlFor={passwordId}>
                Password <span aria-hidden="true">*</span>
              </label>
              <button
                type="button"
                className="text-link-button"
                aria-pressed={showPassword}
                onClick={() => setShowPassword((prev) => !prev)}
              >
                {showPassword ? "Hide" : "Show"}
              </button>
            </div>
            <input
              id={passwordId}
              name="password"
              type={showPassword ? "text" : "password"}
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                if (error) setError(null);
              }}
              autoComplete={
                mode === "login" ? "current-password" : "new-password"
              }
              aria-describedby={mode === "register" ? passwordHintId : undefined}
              minLength={mode === "register" ? 12 : 1}
              maxLength={128}
              required
              placeholder={
                mode === "register" ? "Minimum 12 characters" : "Enter password"
              }
            />
            {mode === "register" && (
              <span id={passwordHintId} className="field-hint">
                Use 12 to 128 characters.
              </span>
            )}
          </div>

          {error && (
            <div className="inline-banner danger" role="alert">
              {error}
            </div>
          )}

          <button
            type="submit"
            className="primary-button auth-submit"
            disabled={submitting}
          >
            {submitting
              ? "Please wait..."
              : mode === "login"
                ? "Sign in"
                : "Create account"}
          </button>
        </form>

        <button
          type="button"
          className="auth-switch"
          onClick={() => {
            setMode((prev) => (prev === "login" ? "register" : "login"));
            setError(null);
          }}
        >
          {mode === "login"
            ? "Need an account? Register a workspace"
            : "Already have an account? Sign in"}
        </button>
      </section>
    </main>
  );
}
