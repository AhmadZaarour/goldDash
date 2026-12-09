import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, request } from "./api";
import { useLanguage } from "./i18n";
import { ErrorBox, Modal } from "./ui";

const path = "/administration/workspace-data";
const statusKey = "workspace-deletion-status";
const pendingKey = "gold-workspace-deletion-request";
const confirmationText = "DELETE WORKSPACE DATA";
const mutationHeaders = { "X-Business-Unit": "showroom" };

interface Deletion {
  id: string;
  deleted_at: string;
  photos_pending: number;
}

interface DeletionStatus {
  enabled: boolean;
  deletion: Deletion | null;
}

export function WorkspaceDataDeletion() {
  const { t } = useLanguage();
  const queries = useQueryClient();
  const status = useQuery({
    queryKey: [statusKey],
    queryFn: () => get<DeletionStatus>(path),
    retry: false,
  });
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [backup, setBackup] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const [cleanupError, setCleanupError] = useState<unknown>();
  const deletion = status.data?.deletion;

  function showDeletion(result: Deletion) {
    queries.setQueryData<DeletionStatus>([statusKey], {
      enabled: true,
      deletion: result,
    });
  }

  async function cleanUp(initial: Deletion) {
    let current = initial;
    setCleanupError(undefined);
    try {
      while (current.photos_pending > 0) {
        const result = await request<Deletion>(`${path}/${current.id}/photos`, {
          method: "POST",
          headers: mutationHeaders,
        });
        showDeletion(result);
        if (result.photos_pending >= current.photos_pending) break;
        current = result;
      }
      await status.refetch();
    } catch (err) {
      setCleanupError(err);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const id = sessionStorage.getItem(pendingKey) ?? crypto.randomUUID();
      sessionStorage.setItem(pendingKey, id);
      const result = await request<Deletion>(`${path}/delete`, {
        method: "POST",
        headers: mutationHeaders,
        body: JSON.stringify({
          request_id: id,
          confirmation,
          backup_reference: backup.trim(),
          password,
        }),
      });
      sessionStorage.removeItem(pendingKey);
      setOpen(false);
      setConfirmation("");
      setBackup("");
      showDeletion(result);
      await Promise.all([
        queries.resetQueries({
          predicate: (query) => query.queryKey[0] !== statusKey,
        }),
        cleanUp(result),
      ]);
    } catch (err) {
      setError(err);
      await status.refetch();
    } finally {
      setPassword("");
      setBusy(false);
    }
  }

  if (!status.data?.enabled) return null;

  return (
    <section className="panel">
      <h2>{t("Delete workspace data")}</h2>
      <p>
        {t(
          "Delete business data across Factory and Showroom. Staff accounts are preserved.",
        )}
      </p>
      <button
        type="button"
        className="secondary danger"
        disabled={busy}
        onClick={() => {
          setConfirmation("");
          setBackup("");
          setPassword("");
          setError(undefined);
          setOpen(true);
        }}
      >
        {t("Delete workspace data")}
      </button>
      {deletion && (
        <div role="status">
          <p>
            {t("Workspace data deleted")}{" "}
            <time dateTime={deletion.deleted_at}>
              {new Date(deletion.deleted_at).toLocaleString()}
            </time>
          </p>
          {deletion.photos_pending > 0 && (
            <>
              <p>
                {t("Photos awaiting deletion")} {deletion.photos_pending}
              </p>
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await cleanUp(deletion);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {t(busy ? "Working…" : "Retry photo cleanup")}
              </button>
            </>
          )}
          <ErrorBox error={cleanupError} />
        </div>
      )}
      {open && (
        <Modal
          title="Delete workspace data"
          close={() => {
            if (!busy) setOpen(false);
          }}
        >
          <form onSubmit={submit}>
            <p>
              {t(
                "This permanently deletes the catalog, inventory, purchases, production, sales, payments, cash records, business settings, and uploaded item photos for Factory and Showroom. Staff accounts are preserved.",
              )}
            </p>
            <p>
              {t(
                "Ask staff to stop entering data and verify a backup of the database and photo storage before continuing.",
              )}
            </p>
            <label>
              {t("Verified backup reference")}
              <input
                value={backup}
                onChange={(event) => setBackup(event.target.value)}
                required
                maxLength={256}
                disabled={busy}
              />
            </label>
            <label>
              {t("Current password")}
              <input
                type="password"
                autoComplete="current-password"
                maxLength={1024}
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                disabled={busy}
              />
            </label>
            <p>
              {t("Type the exact phrase to confirm")}{" "}
              <bdi>
                <strong>{confirmationText}</strong>
              </bdi>
            </p>
            <label>
              {t("Confirmation phrase")}
              <input
                value={confirmation}
                onChange={(event) => setConfirmation(event.target.value)}
                dir="ltr"
                autoComplete="off"
                spellCheck={false}
                required
                disabled={busy}
              />
            </label>
            <ErrorBox error={error} />
            <footer>
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => {
                  setPassword("");
                  setOpen(false);
                }}
              >
                {t("Cancel")}
              </button>
              <button
                type="submit"
                className="secondary danger"
                disabled={
                  busy ||
                  confirmation !== confirmationText ||
                  !backup.trim() ||
                  !password
                }
              >
                {t(busy ? "Working…" : "Delete workspace data")}
              </button>
            </footer>
          </form>
        </Modal>
      )}
    </section>
  );
}
