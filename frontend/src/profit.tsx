import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { get } from "./api";
import { useWorkspaceMode } from "./session";
import { useLanguage } from "./i18n";
import {
  Busy,
  ErrorBox,
  money,
  ReferenceName,
  Select,
  locationField,
} from "./ui";

interface ProfitReport {
  month?: string;
  day?: string;
  timezone: string;
  service_sales_usd: string;
  service_sales_count: number;
  customer_sales_count: number;
  returned_items_count: number;
  sales_usd: string;
  refunds_usd: string;
  net_sales_usd: string;
  gold_value_usd: string;
  making_cost_usd: string;
  restored_cost_usd: string;
  net_cost_usd: string;
  gross_profit_usd: string;
  expenses_usd: string;
  net_profit_usd: string;
  supplier_sales: {
    purity_id: number;
    weight_grams: string;
    settlement_grams: string;
    making_usd: string;
  }[];
  supplier_purchases: {
    purity_id: number;
    gold_grams: string;
    making_usd: string;
  }[];
}

export function useProfitPeriod(initialMonth: string | null = null) {
  const [period, setPeriod] = useState<"month" | "day">("month");
  const [month, setMonth] = useState(initialMonth);
  const [day, setDay] = useState<string | null>(null);
  const daily = period === "day";
  const value = daily ? day : month;
  const valid = daily ? /^\d{4}-\d{2}-\d{2}$/ : /^\d{4}-(0[1-9]|1[0-2])$/;
  return {
    period,
    setPeriod,
    daily,
    value,
    setValue: daily ? setDay : setMonth,
    enabled: value === null || valid.test(value),
  };
}

export function ProfitPeriodFields({
  picker,
  defaultValue,
}: {
  picker: ReturnType<typeof useProfitPeriod>;
  defaultValue?: string;
}) {
  const { t } = useLanguage();
  return (
    <>
      <label>
        {t("Period")}
        <select
          value={picker.period}
          onChange={(e) =>
            picker.setPeriod(e.target.value === "day" ? "day" : "month")
          }
        >
          <option value="month">{t("Month")}</option>
          <option value="day">{t("Day")}</option>
        </select>
      </label>
      <label>
        {t(picker.daily ? "Day" : "Month")}
        <input
          type={picker.daily ? "date" : "month"}
          value={picker.value ?? defaultValue ?? ""}
          onChange={(e) => picker.setValue(e.target.value)}
        />
      </label>
    </>
  );
}

export function MonthlyProfitView() {
  const combined = useWorkspaceMode() === "both";
  const { t } = useLanguage();
  const picker = useProfitPeriod();
  const { period, daily, value, enabled } = picker;
  const [location, setLocation] = useState("");
  const report = useQuery({
    queryKey: ["list", "showroom-profit", period, value, location],
    queryFn: () => {
      const params = new URLSearchParams();
      if (value) params.set(period, value);
      if (location) params.set("location_id", location);
      const query = params.toString();
      return get<ProfitReport>(
        `/insights/${daily ? "daily" : "monthly"}-profit` +
          (query ? "?" + query : ""),
      );
    },
    enabled,
    refetchInterval: value === null ? 60_000 : false,
    refetchOnWindowFocus: value === null ? "always" : false,
  });
  const data = report.data;
  return (
    <section className="panel">
      <h2>{t(daily ? "Daily profit" : "Monthly profit")}</h2>
      <p>
        {t(
          "Customer sales valued at the gold price recorded at sale, after making costs and shop expenses.",
        )}
      </p>
      <div className="filters">
        <ProfitPeriodFields picker={picker} defaultValue={data?.[period]} />
        <label>
          {t("Location")}
          <Select
            field={{
              ...locationField,
              optional: true,
              filter: undefined,
              required: false,
            }}
            value={location}
            change={setLocation}
          />
        </label>
      </div>
      {value === "" && (
        <p>
          {t(
            daily
              ? "Choose a day to see profit."
              : "Choose a month to see profit.",
          )}
        </p>
      )}
      {report.isFetching && <Busy />}
      <ErrorBox error={report.error} />
      {data && (
        <>
          <small>
            {t("Reporting timezone")}: <bdi>{data.timezone}</bdi> ·{" "}
            {t(
              daily
                ? "The current day includes transactions recorded so far."
                : "The current month includes transactions recorded so far.",
            )}
          </small>
          <div className="stats">
            {(
              [
                ["Estimated net profit (USD)", data.net_profit_usd],
                [
                  "Gross profit including services (USD)",
                  data.gross_profit_usd,
                ],
                ["Shop expenses (USD)", data.expenses_usd],
              ] as const
            ).map(([label, value]) => (
              <div className="stat" key={label}>
                <span>{t(label)}</span>
                <strong dir="ltr">${money(value)}</strong>
              </div>
            ))}
          </div>
          <p>
            {t("Pieces sold")}: {data.customer_sales_count} ·{" "}
            {t("Pieces returned")}: {data.returned_items_count}
          </p>
          <dl className="profit-breakdown">
            {(
              [
                ["Customer sales collected", data.sales_usd],
                ["Service receipts", data.service_sales_usd],
                ["Less customer refunds", data.refunds_usd],
                ["Net customer sales", data.net_sales_usd],
                ["Gold value at sale", data.gold_value_usd],
                ["Making cost on sold pieces", data.making_cost_usd],
                ["Less cost restored by returns", data.restored_cost_usd],
                ["Net cost of sold pieces", data.net_cost_usd],
              ] as const
            ).map(([label, value]) => (
              <div key={label}>
                <dt>{t(label)}</dt>
                <dd dir="ltr">${money(value)}</dd>
              </div>
            ))}
          </dl>
          <p>
            <small>
              {t(
                "Gold value uses the recorded gold charge and the gold price at sale. Collected prices include discounts. Returns reverse the original sale valuation on the return date.",
              )}
            </small>
          </p>
          <p>
            <small>
              {t(
                "Supplier payments and owner withdrawals are balance movements, not profit expenses.",
              )}
            </small>
          </p>
          <h3>{t("Supplier trades — separate from profit")}</h3>
          <p>
            {t(
              "Gold stays in its own purity. Supplier USD making charges below are booked amounts, not supplier profit or cash received.",
            )}
          </p>
          <h4>{t("Supplier purchases (pieces and bulk)")}</h4>
          {data.supplier_purchases.length ? (
            data.supplier_purchases.map((row) => (
              <p key={row.purity_id}>
                <ReferenceName resource="goldpurities" value={row.purity_id} />{" "}
                · {t("Gold owed")}: <bdi>{row.gold_grams} g</bdi> ·{" "}
                {t("Making charge (USD)")}: <bdi>${money(row.making_usd)}</bdi>
              </p>
            ))
          ) : (
            <p>
              {t(
                daily
                  ? "No supplier purchases on this day."
                  : "No supplier purchases this month.",
              )}
            </p>
          )}
          {combined && (
            <>
              <h4>{t("Supplier bulk sales")}</h4>
              {data.supplier_sales.length ? (
                data.supplier_sales.map((row) => (
                  <p key={row.purity_id}>
                    <ReferenceName
                      resource="goldpurities"
                      value={row.purity_id}
                    />{" "}
                    · {t("Weight (g)")}: <bdi>{row.weight_grams}</bdi> ·{" "}
                    {t("Gold receivable")}: <bdi>{row.settlement_grams} g</bdi>{" "}
                    · {t("Making charge (USD)")}:{" "}
                    <bdi>${money(row.making_usd)}</bdi>
                  </p>
                ))
              ) : (
                <p>
                  {t(
                    daily
                      ? "No supplier bulk sales on this day."
                      : "No supplier bulk sales this month.",
                  )}
                </p>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
