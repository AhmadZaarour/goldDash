import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { InventoryLabelPrinter } from "./inventory-label-printer";
import type { InventoryPrinterSettings } from "./inventory-label-bluetooth";

type PrinterTransport = typeof import("./inventory-label-bluetooth");
type PrinterState = ReturnType<PrinterTransport["getPrinterState"]>;

const transport = vi.hoisted(() => ({
  subscribeToPrinter: vi.fn<PrinterTransport["subscribeToPrinter"]>(),
  getPrinterState: vi.fn<PrinterTransport["getPrinterState"]>(),
  connectPrinter: vi.fn<PrinterTransport["connectPrinter"]>(),
  printInventoryLabels: vi.fn<PrinterTransport["printInventoryLabels"]>(),
}));
vi.mock("./inventory-label-bluetooth", () => transport);

const barcode = "GI0123ABXZ";
const settingsKey = "gold-k3-label-settings";
const listeners = new Set<() => void>();
let state: PrinterState;

function setPrinterState(next: PrinterState) {
  state = next;
  for (const listener of listeners) listener();
}

beforeEach(() => {
  vi.stubGlobal("isSecureContext", true);
  Object.defineProperty(navigator, "bluetooth", {
    configurable: true,
    value: {},
  });
  state = { connected: false, busy: false };
  transport.getPrinterState.mockImplementation(() => state);
  transport.subscribeToPrinter.mockImplementation((listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
  });
  transport.connectPrinter.mockImplementation(async () => {
    setPrinterState({ connected: true, busy: false });
  });
  transport.printInventoryLabels.mockImplementation(
    async (barcodes, _settings, complete) => {
      setPrinterState({ connected: true, busy: true });
      complete(barcodes.length);
      setPrinterState({ connected: true, busy: false });
    },
  );
});

afterEach(() => {
  cleanup();
  listeners.clear();
  localStorage.removeItem(settingsKey);
  Reflect.deleteProperty(navigator, "bluetooth");
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

describe("InventoryLabelPrinter", () => {
  it("validates setup, connects, and prints the short code only on request", async () => {
    const user = userEvent.setup();
    render(<InventoryLabelPrinter items={[{ id: 1, barcode }]} />);
    const printButton = () =>
      screen.getByRole("button", { name: "Print label" });
    await user.click(printButton());
    expect(transport.connectPrinter).not.toHaveBeenCalled();
    expect(transport.printInventoryLabels).not.toHaveBeenCalled();

    const width = screen.getByLabelText("Full tag width (mm)");
    const height = screen.getByLabelText("Full tag height (mm)");
    const faceLeft = screen.getByLabelText("Face left offset (mm)");
    expect(width).toHaveProperty("value", "48");
    expect(height).toHaveProperty("value", "30");
    expect(faceLeft).toHaveProperty("value", "1");
    expect(screen.getByLabelText("Face top offset (mm)")).toHaveProperty(
      "value",
      "2.5",
    );
    expect(screen.getByLabelText("Face orientation")).toHaveProperty(
      "value",
      "landscape",
    );
    expect(screen.getByLabelText("Paper type")).toHaveProperty("value", "gaps");
    expect(screen.getByLabelText("Print density")).toHaveProperty("value", "3");

    await user.clear(width);
    await user.type(width, "25");
    await user.clear(height);
    await user.type(height, "20");
    await user.clear(faceLeft);
    await user.type(faceLeft, "6");

    const save = screen.getByRole("button", { name: "Save" });
    await user.click(save);
    expect(screen.getByRole("alert").textContent).toBe(
      "The label must fit inside the full tag.",
    );
    expect(localStorage.getItem(settingsKey)).toBeNull();

    await user.clear(faceLeft);
    await user.type(faceLeft, "5");
    await user.selectOptions(screen.getByLabelText("Paper type"), "black");
    await user.selectOptions(screen.getByLabelText("Print density"), "4");
    await user.click(save);

    const settings: InventoryPrinterSettings = {
      width: 25,
      height: 20,
      faceLeft: 5,
      faceTop: 2.5,
      faceOrientation: "landscape",
      paper: "black",
      density: 4,
    };
    expect(JSON.parse(localStorage.getItem(settingsKey) ?? "null")).toEqual(
      settings,
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(transport.connectPrinter).not.toHaveBeenCalled();
    expect(transport.printInventoryLabels).not.toHaveBeenCalled();

    const connect = screen.getByRole("button", { name: "Connect printer" });
    await waitFor(() => expect(connect).toHaveProperty("disabled", false));
    await user.click(connect);
    expect(await screen.findByText("Printer connected")).toBeTruthy();
    expect(transport.connectPrinter).toHaveBeenCalledOnce();
    expect(transport.printInventoryLabels).not.toHaveBeenCalled();

    await user.click(printButton());
    expect((await screen.findByRole("status")).textContent).toBe(
      "Labels printed.",
    );
    expect(transport.printInventoryLabels).toHaveBeenCalledExactlyOnceWith(
      ["000017"],
      settings,
      expect.any(Function),
    );
  });

  it("disables printing without browser Bluetooth support", async () => {
    Reflect.deleteProperty(navigator, "bluetooth");
    const user = userEvent.setup();
    render(<InventoryLabelPrinter items={[{ id: 1, barcode }]} />);
    const print = screen.getByRole("button", { name: "Print label" });
    expect(print).toHaveProperty("disabled", true);
    await user.click(print);
    expect(
      screen.getByText(
        "Bluetooth printing requires HTTPS and a compatible browser.",
      ),
    ).toBeTruthy();
    expect(transport.connectPrinter).not.toHaveBeenCalled();
    expect(transport.printInventoryLabels).not.toHaveBeenCalled();
  });

  it("retains the completed count and cannot resend an interrupted batch", async () => {
    const settings: InventoryPrinterSettings = {
      width: 25,
      height: 20,
      faceLeft: 5,
      faceTop: 0,
      faceOrientation: "landscape",
      paper: "gaps",
      density: 3,
    };
    localStorage.setItem(settingsKey, JSON.stringify(settings));
    setPrinterState({ connected: true, busy: false });
    transport.printInventoryLabels.mockImplementationOnce(
      async (_barcodes, _settings, complete) => {
        complete(1);
        throw new Error(
          "Printing stopped. Check the printer before printing again.",
        );
      },
    );
    const user = userEvent.setup();
    render(
      <InventoryLabelPrinter
        items={[
          { id: 1, barcode },
          { id: 2, barcode: "GI5678JKMZ" },
        ]}
      />,
    );
    const print = await screen.findByRole("button", { name: "Print labels" });
    await user.click(print);
    expect((await screen.findByRole("status")).textContent).toContain("1/2");
    expect(
      screen.getByText("Reprint missing labels from Piece details."),
    ).toBeTruthy();
    expect(print).toHaveProperty("disabled", true);
    await user.click(print);
    expect(transport.printInventoryLabels).toHaveBeenCalledOnce();
  });

  it("does not print a legacy barcode", async () => {
    const user = userEvent.setup();
    render(
      <InventoryLabelPrinter items={[{ id: 1, barcode: "legacy-ring" }]} />,
    );
    const print = screen.getByRole("button", { name: "Print label" });
    expect(print).toHaveProperty("disabled", true);
    await user.click(print);
    expect(
      screen.getByText("Only generated inventory barcodes can be printed."),
    ).toBeTruthy();
    expect(transport.connectPrinter).not.toHaveBeenCalled();
    expect(transport.printInventoryLabels).not.toHaveBeenCalled();
  });
});
