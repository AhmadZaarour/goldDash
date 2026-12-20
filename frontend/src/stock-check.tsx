import { useId, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Camera } from "lucide-react";
import { request } from "./api";
import {
  isGeneratedInventoryBarcode,
  normalizeBarcode,
} from "./barcode-camera";
import { CameraScanner } from "./barcode-scanner";
import { useLanguage } from "./i18n";
import { inventoryLabelId } from "./inventory-label";
import { Busy, ErrorBox, Modal, ReferenceName } from "./ui";

interface StockCheckItem {
  id: number;
  barcode: string;
  product_name: string;
  weight: string;
  location_id: number;
}

interface StockCheckSnapshot {
  items: StockCheckItem[];
  other_numeric_barcodes: string[];
}

export function StockCheck({
  location,
  close,
}: {
  location?: string;
  close: () => void;
}) {
  const { t } = useLanguage();
  const checkId = useId();
  const [input, setInput] = useState("");
  const [camera, setCamera] = useState(false);
  const [check, setCheck] = useState({
    checked: new Set<number>(),
    message: "",
    barcode: "",
  });
  const snapshot = useQuery({
    queryKey: ["stock-check", checkId, location],
    queryFn: ({ signal }) =>
      request<StockCheckSnapshot>(
        `/inventory/stock-check${location ? `?location_id=${encodeURIComponent(location)}` : ""}`,
        { signal },
      ),
    staleTime: "static",
    gcTime: 0,
  });
  const items = snapshot.data?.items;
  const byBarcode = useMemo(
    () => new Map(items?.map((item) => [item.barcode, item])),
    [items],
  );
  const byId = useMemo(
    () => new Map(items?.map((item) => [item.id, item])),
    [items],
  );
  const otherCodes = useMemo(
    () => new Set(snapshot.data?.other_numeric_barcodes),
    [snapshot.data],
  );
  const remaining = items?.filter((item) => !check.checked.has(item.id)) ?? [];

  function scan(value: string, allowShortLabel = true) {
    const code = normalizeBarcode(value);
    setInput("");
    setCheck((current) => {
      if (!code) {
        return {
          ...current,
          message: "Enter a barcode of 1 to 50 characters.",
          barcode: "",
        };
      }
      const exact = byBarcode.get(code);
      const shortId = allowShortLabel ? inventoryLabelId(code) : undefined;
      const byShortId = shortId === undefined ? undefined : byId.get(shortId);
      const short =
        byShortId && isGeneratedInventoryBarcode(byShortId.barcode)
          ? byShortId
          : undefined;
      if (short && ((exact && exact.id !== short.id) || otherCodes.has(code))) {
        return {
          ...current,
          message:
            "This label matches more than one piece. Enter the full inventory barcode.",
          barcode: code,
        };
      }
      const item = exact ?? short;
      if (!item) {
        return {
          ...current,
          message: "This barcode is outside this stock check.",
          barcode: code,
        };
      }
      if (current.checked.has(item.id)) {
        return {
          ...current,
          message: "This piece is already checked.",
          barcode: item.barcode,
        };
      }
      return {
        checked: new Set(current.checked).add(item.id),
        message: "Piece checked.",
        barcode: item.barcode,
      };
    });
  }

  return (
    <Modal title="Check inventory" close={close}>
      <p>
        {t("Location")} ·{" "}
        {location ? (
          <ReferenceName resource="locations" value={location} />
        ) : (
          t("All locations")
        )}
      </p>
      {snapshot.isLoading && <Busy />}
      <ErrorBox error={snapshot.error} />
      {snapshot.isError && (
        <button type="button" onClick={() => void snapshot.refetch()}>
          {t("Try again")}
        </button>
      )}
      {items && items.length === 0 && (
        <p>{t("No in-stock pieces to check.")}</p>
      )}
      {!!items?.length && (
        <>
          <p>
            {t("Checked pieces")}{" "}
            <bdi>
              {check.checked.size} / {items.length}
            </bdi>
            {" · "}
            {t("Remaining pieces")} <bdi>{remaining.length}</bdi>
          </p>
          {remaining.length > 0 && (
            <>
              <form
                className="scan"
                onSubmit={(event) => {
                  event.preventDefault();
                  scan(input);
                }}
              >
                <input
                  aria-label={t("Scan or enter barcode")}
                  placeholder={t("Scan or enter barcode")}
                  value={input}
                  maxLength={50}
                  autoFocus
                  onChange={(e) => setInput(e.target.value)}
                />
                <button type="submit" className="secondary">
                  {t("Check piece")}
                </button>
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setCamera(!camera)}
                >
                  <Camera size={17} />
                  {t(camera ? "Stop camera" : "Scan barcode")}
                </button>
              </form>
              {camera && (
                <CameraScanner continuous allowInventoryQr onRead={scan} />
              )}
            </>
          )}
          {(remaining.length === 0 || check.message) && (
            <p role="status" className="notice">
              {remaining.length === 0
                ? t("All in-stock pieces are accounted for.")
                : t(check.message)}
              {remaining.length > 0 && check.barcode && (
                <>
                  {" "}
                  · <bdi>{check.barcode}</bdi>
                </>
              )}
            </p>
          )}
          {remaining.length > 0 && (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{t("Barcode")}</th>
                    <th>{t("Product")}</th>
                    <th>{t("Weight (g)")}</th>
                    {!location && <th>{t("Location")}</th>}
                  </tr>
                </thead>
                <tbody>
                  {remaining.map((item) => (
                    <tr key={item.id}>
                      <td data-label={t("Barcode")}>
                        <bdi>{item.barcode}</bdi>
                      </td>
                      <td data-label={t("Product")}>{item.product_name}</td>
                      <td data-label={t("Weight (g)")}>
                        <bdi>{item.weight}</bdi>
                      </td>
                      {!location && (
                        <td data-label={t("Location")}>
                          <ReferenceName
                            resource="locations"
                            value={item.location_id}
                          />
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}
