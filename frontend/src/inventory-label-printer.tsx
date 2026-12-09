import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { request } from "./api";
import { useLanguage } from "./i18n";
import {
  inventoryLabelCode,
  validateInventoryLabelLayout,
  type InventoryLabelDetails,
  type InventoryLabelJob,
} from "./inventory-label";
import type { InventoryPrinterSettings } from "./inventory-label-bluetooth";

type Transport = typeof import("./inventory-label-bluetooth");
const storageKey = "gold-k3-label-settings";
const unconnected = { connected: false, busy: false };
const noSubscription = () => () => {};
const noConnection = () => unconnected;

function readSettings(): InventoryPrinterSettings | undefined {
  try {
    const data = localStorage.getItem(storageKey);
    if (!data) return;
    const settings = JSON.parse(data) as InventoryPrinterSettings | null;
    if (
      settings &&
      validateInventoryLabelLayout(settings) &&
      ["gaps", "black", "transparent"].includes(settings.paper) &&
      Number.isInteger(settings.density) &&
      settings.density >= 1 &&
      settings.density <= 5
    )
      return settings;
  } catch {
    return;
  }
}

const initialSettings: InventoryPrinterSettings = {
  width: 48,
  height: 30,
  // Center the first-run barcode near the shop's NiimBlue preview placement.
  faceLeft: 1,
  faceTop: 2.5,
  faceOrientation: "landscape",
  paper: "gaps",
  density: 3,
};

const measurements = [
  ["width", "Full tag width (mm)", 20, 82],
  ["height", "Full tag height (mm)", 15, 300],
  ["faceLeft", "Face left offset (mm)", 0, 82],
  ["faceTop", "Face top offset (mm)", 0, 300],
] as const;

export function InventoryLabelPrinter({
  items,
  label,
}: {
  items: Array<{ id: number; barcode?: unknown }>;
  label?: string;
}) {
  const { t } = useLanguage();
  const [settings, setSettings] = useState(readSettings);
  const [draft, setDraft] = useState(settings ?? initialSettings);
  const [editing, setEditing] = useState(false);
  const [transport, setTransport] = useState<Transport>();
  const [error, setError] = useState("");
  const [completed, setCompleted] = useState<number>();
  const [batchStopped, setBatchStopped] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const preparation = useRef<AbortController>(null);
  const supported = window.isSecureContext && "bluetooth" in navigator;
  const barcodes = items.flatMap((item) => {
    const labelCode = inventoryLabelCode(item);
    return labelCode ? [labelCode] : [];
  });
  const printable = items.length > 0 && barcodes.length === items.length;
  const { connected, busy: printerBusy } = useSyncExternalStore(
    transport?.subscribeToPrinter ?? noSubscription,
    transport?.getPrinterState ?? noConnection,
  );
  const busy = preparing || printerBusy;

  useEffect(() => () => preparation.current?.abort(), []);

  useEffect(() => {
    if (!supported || !printable) return;
    let active = true;
    // Preload before Connect so the browser's picker can use that tap directly.
    void import("./inventory-label-bluetooth").then(
      (module) => {
        if (active) setTransport(module);
      },
      () => {
        if (active) setError("The printer could not connect.");
      },
    );
    return () => {
      active = false;
    };
  }, [supported, printable]);

  function beginSettings() {
    setDraft(settings ?? initialSettings);
    setError("");
    setEditing(true);
  }

  function saveSettings() {
    if (
      !validateInventoryLabelLayout(draft) ||
      !Number.isInteger(draft.density) ||
      draft.density < 1 ||
      draft.density > 5
    ) {
      setError("The label must fit inside the full tag.");
      return;
    }
    try {
      localStorage.setItem(storageKey, JSON.stringify(draft));
    } catch {
      // The current dialog can still print with the in-memory settings.
    }
    setSettings(draft);
    setError("");
    setEditing(false);
  }

  async function connect() {
    if (!transport || transport.getPrinterState().busy) return;
    setCompleted(undefined);
    setError("");
    try {
      await transport.connectPrinter();
    } catch (error) {
      setError(
        error instanceof Error
          ? error.message
          : "The printer could not connect.",
      );
    }
  }

  async function print() {
    if (!settings) {
      beginSettings();
      return;
    }
    if (!transport || preparation.current || transport.getPrinterState().busy)
      return;

    setCompleted(undefined);
    setError("");
    let jobs: InventoryLabelJob[] = barcodes.map((barcode) => ({ barcode }));
    if (settings.detailsFace) {
      const controller = new AbortController();
      preparation.current = controller;
      setPreparing(true);
      try {
        const params = new URLSearchParams(
          items.map(({ id }) => ["item_id", String(id)]),
        );
        const details = await request<InventoryLabelDetails[]>(
          `/inventory/label-details?${params}`,
          { signal: controller.signal },
        );
        const byId = new Map(
          details.map(({ id, weight, karat }) => [id, { id, weight, karat }]),
        );
        jobs = jobs.map((job, index) => {
          const item = byId.get(items[index].id);
          if (!item) {
            throw new Error("Piece details are unavailable for printing.");
          }
          return { ...job, details: item };
        });
      } catch {
        if (!controller.signal.aborted)
          setError("Piece details are unavailable for printing.");
        return;
      } finally {
        preparation.current = null;
        if (!controller.signal.aborted) setPreparing(false);
      }
      if (controller.signal.aborted) return;
    }

    setCompleted(0);
    try {
      await transport.printInventoryLabels(jobs, settings, setCompleted);
    } catch (error) {
      if (items.length > 1) setBatchStopped(true);
      setError(
        error instanceof Error
          ? error.message
          : "Printing stopped. Check the printer before printing again.",
      );
    }
  }

  const printLabel =
    label ?? (items.length === 1 ? "Print label" : "Print labels");
  const detailsFace = draft.detailsFace;
  return (
    <section aria-label={t("Printer settings")}>
      <div className="actions">
        {printable && supported && settings && !connected && !batchStopped ? (
          <button
            type="button"
            disabled={busy || editing || !transport}
            onClick={() => void connect()}
          >
            {t(busy ? "Connecting printer…" : "Connect printer")}
          </button>
        ) : (
          <button
            type="button"
            disabled={
              !printable || !supported || busy || editing || batchStopped
            }
            onClick={() => void print()}
          >
            {t(printLabel)}
          </button>
        )}
        {printable && supported && settings && !editing && !batchStopped && (
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={beginSettings}
          >
            {t("Printer settings")}
          </button>
        )}
      </div>
      {!printable && (
        <p className="muted">
          {t("Only generated inventory barcodes can be printed.")}
        </p>
      )}
      {printable && !supported && (
        <p className="muted">
          {t("Bluetooth printing requires HTTPS and a compatible browser.")}
        </p>
      )}
      {editing && (
        <fieldset disabled={busy}>
          <div className="form-grid">
            {measurements.map(([key, name, min, max]) => (
              <label key={key}>
                {t(name)}
                <input
                  type="number"
                  min={min}
                  max={max}
                  step="0.125"
                  value={Number.isFinite(draft[key]) ? draft[key] : ""}
                  onChange={(event) => {
                    const value = event.currentTarget.valueAsNumber;
                    setDraft((current) => ({ ...current, [key]: value }));
                  }}
                />
              </label>
            ))}
            <label>
              {t("Face orientation")}
              <select
                value={draft.faceOrientation}
                onChange={(event) => {
                  const faceOrientation =
                    event.currentTarget.value === "portrait"
                      ? "portrait"
                      : "landscape";
                  setDraft((current) => ({ ...current, faceOrientation }));
                }}
              >
                <option value="landscape">{t("Landscape (20 × 10 mm)")}</option>
                <option value="portrait">{t("Portrait (10 × 20 mm)")}</option>
              </select>
            </label>
            <label>
              <input
                type="checkbox"
                checked={!!detailsFace}
                onChange={(event) => {
                  const enabled = event.currentTarget.checked;
                  setDraft((current) => ({
                    ...current,
                    detailsFace: enabled
                      ? {
                          left: current.faceLeft,
                          top: current.faceTop + current.height / 2,
                          orientation: current.faceOrientation,
                        }
                      : undefined,
                  }));
                }}
              />
              {t("Print piece details on second face")}
            </label>
            {detailsFace && (
              <>
                {(
                  [
                    ["left", "Details left offset (mm)", 82],
                    ["top", "Details top offset (mm)", 300],
                  ] as const
                ).map(([key, name, max]) => (
                  <label key={key}>
                    {t(name)}
                    <input
                      type="number"
                      min="0"
                      max={max}
                      step="0.125"
                      value={
                        Number.isFinite(detailsFace[key])
                          ? detailsFace[key]
                          : ""
                      }
                      onChange={(event) => {
                        const value = event.currentTarget.valueAsNumber;
                        setDraft((current) => ({
                          ...current,
                          detailsFace: { ...detailsFace, [key]: value },
                        }));
                      }}
                    />
                  </label>
                ))}
                <label>
                  {t("Details face orientation")}
                  <select
                    value={detailsFace.orientation}
                    onChange={(event) => {
                      const orientation =
                        event.currentTarget.value === "portrait"
                          ? "portrait"
                          : "landscape";
                      setDraft((current) => ({
                        ...current,
                        detailsFace: { ...detailsFace, orientation },
                      }));
                    }}
                  >
                    <option value="landscape">
                      {t("Landscape (20 × 10 mm)")}
                    </option>
                    <option value="portrait">
                      {t("Portrait (10 × 20 mm)")}
                    </option>
                  </select>
                </label>
              </>
            )}
            <label>
              {t("Paper type")}
              <select
                value={draft.paper}
                onChange={(event) => {
                  const paper = event.currentTarget
                    .value as InventoryPrinterSettings["paper"];
                  setDraft((current) => ({ ...current, paper }));
                }}
              >
                <option value="gaps">{t("Gap labels")}</option>
                <option value="black">{t("Black mark labels")}</option>
                <option value="transparent">{t("Transparent labels")}</option>
              </select>
            </label>
            <label>
              {t("Print density")}
              <select
                value={draft.density}
                onChange={(event) => {
                  const density = Number(event.currentTarget.value);
                  setDraft((current) => ({ ...current, density }));
                }}
              >
                {[1, 2, 3, 4, 5].map((density) => (
                  <option key={density}>{density}</option>
                ))}
              </select>
            </label>
          </div>
          <div className="actions">
            <button type="button" onClick={saveSettings}>
              {t("Save")}
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setEditing(false);
                setError("");
              }}
            >
              {t("Cancel")}
            </button>
          </div>
        </fieldset>
      )}
      {error && (
        <p className="notice error" role="alert">
          {t(error)}
        </p>
      )}
      {batchStopped && (
        <p className="muted">
          {t("Reprint missing labels from Piece details.")}
        </p>
      )}
      {completed !== undefined && (
        <p
          role="status"
          className={
            completed === items.length && !error ? "notice success" : "muted"
          }
        >
          {busy && !error && t("Printing labels…")}
          {!busy &&
            !error &&
            completed === items.length &&
            t("Labels printed.")}
          {(busy || error) && (
            <>
              {" "}
              {t("Labels completed")} {completed}/{items.length}
            </>
          )}
        </p>
      )}
      {preparing && <p role="status">{t("Preparing labels…")}</p>}
      {connected && !preparing && completed === undefined && (
        <p className="muted">{t("Printer connected")}</p>
      )}
    </section>
  );
}
