import { beforeEach, describe, expect, it, vi } from "vitest";
import type { InventoryPrinterSettings } from "./inventory-label-bluetooth";

const mocks = vi.hoisted(() => ({
  connect: vi.fn(),
  disconnect: vi.fn(),
  isConnected: vi.fn(),
  getModelMetadata: vi.fn(),
  on: vi.fn(),
  getPrintTaskType: vi.fn(),
  startHeartbeat: vi.fn(),
  stopHeartbeat: vi.fn(),
  newPrintTask: vi.fn(),
  cancelStatusPoll: vi.fn(),
  setDefaultPacketTimeout: vi.fn(),
  encodeCanvas: vi.fn(),
  renderInventoryLabel: vi.fn(),
}));

vi.mock("@mmote/niimbluelib", () => ({
  ConnectResult: {
    Success: "success",
    Disconnect: "disconnect",
    FirmwareErrors: "firmware-errors",
  },
  ImageEncoder: { encodeCanvas: mocks.encodeCanvas },
  LabelType: {
    WithGaps: "with-gaps",
    Black: "black",
    Transparent: "transparent",
  },
  PageColorType: { SingleColor: "single-color" },
  PrinterModel: { K3: "K3", K3_W: "K3_W", K3_ITD: "K3_ITD" },
  NiimbotBluetoothClient: class {
    connect = mocks.connect;
    disconnect = mocks.disconnect;
    isConnected = mocks.isConnected;
    getModelMetadata = mocks.getModelMetadata;
    on = mocks.on;
    getPrintTaskType = mocks.getPrintTaskType;
    startHeartbeat = mocks.startHeartbeat;
    stopHeartbeat = mocks.stopHeartbeat;
    setFetchRfidOnPrintEnd() {}
    protocol = {
      newPrintTask: mocks.newPrintTask,
      cancelStatusPoll: mocks.cancelStatusPoll,
      setDefaultPacketTimeout: mocks.setDefaultPacketTimeout,
    };
  },
}));

vi.mock("./inventory-label", () => ({
  renderInventoryLabel: mocks.renderInventoryLabel,
}));

const settings: InventoryPrinterSettings = {
  width: 30,
  height: 40,
  faceLeft: 4,
  faceTop: 10,
  faceOrientation: "portrait",
  paper: "gaps",
  density: 3,
};
const labels = [
  {
    barcode: "GI0123ABXZ",
    details: { id: 1, weight: "5.230", karat: 21, making_per_gram: "6.50" },
  },
  { barcode: "GI5678JKMZ" },
  { barcode: "GI0123NPRT" },
];

function printTask(prefix: string, history: string[] = []) {
  function action(name: string) {
    return vi.fn(async () => {
      history.push(`${prefix}:${name}`);
    });
  }
  return {
    printInit: action("init"),
    printPage: action("page"),
    waitForPageFinished: action("page-finished"),
    waitForFinished: action("finished"),
    printEnd: vi.fn(async () => {
      history.push(`${prefix}:end`);
      return true;
    }),
  };
}

function pending() {
  let resolve!: () => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<void>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

let printer: typeof import("./inventory-label-bluetooth");
beforeEach(async () => {
  vi.resetModules();
  vi.resetAllMocks();
  mocks.connect.mockResolvedValue({ result: "success" });
  mocks.isConnected.mockReturnValue(true);
  mocks.getModelMetadata.mockReturnValue({ model: "K3" });
  mocks.renderInventoryLabel.mockResolvedValue(
    document.createElement("canvas"),
  );
  printer = await import("./inventory-label-bluetooth");
});

describe("inventory label Bluetooth printing", () => {
  it.each(["K3", "K3_W", "K3_ITD"])("connects a %s printer", async (model) => {
    mocks.getModelMetadata.mockReturnValue({ model });
    const states: ReturnType<typeof printer.getPrinterState>[] = [];
    const unsubscribe = printer.subscribeToPrinter(() =>
      states.push(printer.getPrinterState()),
    );
    await printer.connectPrinter();
    unsubscribe();
    expect(states).toEqual([
      { connected: false, busy: true },
      { connected: true, busy: false },
    ]);
    expect(mocks.disconnect).not.toHaveBeenCalled();
  });

  it("disconnects an unsupported printer before accepting a job", async () => {
    mocks.getModelMetadata.mockReturnValue({ model: "B1" });
    await expect(printer.connectPrinter()).rejects.toThrow(/NIIMBOT K3/);
    expect(mocks.disconnect).toHaveBeenCalledTimes(1);
    expect(printer.getPrinterState()).toEqual({
      connected: false,
      busy: false,
    });
    await expect(
      printer.printInventoryLabels(labels, settings, vi.fn()),
    ).rejects.toThrow();
    expect(mocks.newPrintTask).not.toHaveBeenCalled();
  });

  it.each(["D110M_V4", undefined])(
    "uses the detected print task or the NiimBlue fallback for %s",
    async (taskType) => {
      const history: string[] = [];
      const first = printTask("first", history);
      const second = printTask("second", history);
      const canvas = document.createElement("canvas");
      const firstImage = { name: "first image" };
      const secondImage = { name: "second image" };
      mocks.getPrintTaskType.mockReturnValue(taskType);
      mocks.newPrintTask.mockReturnValueOnce(first).mockReturnValueOnce(second);
      mocks.renderInventoryLabel.mockResolvedValue(canvas);
      mocks.encodeCanvas
        .mockReturnValueOnce(firstImage)
        .mockReturnValueOnce(secondImage);
      mocks.stopHeartbeat.mockImplementation(() => history.push("pause"));
      mocks.startHeartbeat.mockImplementation(() => history.push("resume"));
      await printer.connectPrinter();

      await printer.printInventoryLabels(
        labels.slice(0, 2),
        settings,
        (count) => history.push(`confirmed:${count}`),
      );

      expect(mocks.renderInventoryLabel).toHaveBeenNthCalledWith(
        1,
        labels[0].barcode,
        settings,
        labels[0].details,
      );
      expect(mocks.renderInventoryLabel).toHaveBeenNthCalledWith(
        2,
        labels[1].barcode,
        settings,
        undefined,
      );
      expect(mocks.encodeCanvas).toHaveBeenCalledWith(
        canvas,
        "single-color",
        "top",
      );
      expect(mocks.newPrintTask.mock.calls).toEqual(
        Array.from({ length: 2 }, () => [
          taskType ?? "B1",
          { totalPages: 1, labelType: "with-gaps", density: 3, speed: 1 },
        ]),
      );
      expect(first.printPage).toHaveBeenCalledExactlyOnceWith(firstImage, 1);
      expect(second.printPage).toHaveBeenCalledExactlyOnceWith(secondImage, 1);
      expect(history).toEqual([
        "pause",
        "first:init",
        "first:page",
        "first:page-finished",
        "first:finished",
        "confirmed:1",
        "first:end",
        "second:init",
        "second:page",
        "second:page-finished",
        "second:finished",
        "confirmed:2",
        "second:end",
        "resume",
      ]);
    },
  );

  it("locks a running job and stops without resending after an unconfirmed label", async () => {
    const first = printTask("first");
    const second = printTask("second");
    const awaitingStatus = pending();
    const status = pending();
    second.waitForPageFinished.mockImplementation(() => {
      awaitingStatus.resolve();
      return status.promise;
    });
    mocks.newPrintTask.mockReturnValueOnce(first).mockReturnValueOnce(second);
    await printer.connectPrinter();

    const confirmed = vi.fn();
    const printed = printer.printInventoryLabels(labels, settings, confirmed);
    await awaitingStatus.promise;
    expect(printer.getPrinterState()).toEqual({ connected: true, busy: true });
    expect(confirmed).toHaveBeenCalledExactlyOnceWith(1);
    await expect(
      printer.printInventoryLabels([labels[2]], settings, vi.fn()),
    ).rejects.toThrow();

    const failed = expect(printed).rejects.toThrow(/Check the printer/);
    status.reject(new Error("The second status acknowledgement was lost"));
    await failed;
    expect(confirmed).toHaveBeenCalledExactlyOnceWith(1);
    expect(mocks.newPrintTask).toHaveBeenCalledTimes(2);
    expect(mocks.renderInventoryLabel).toHaveBeenCalledTimes(2);
    expect(second.printPage).toHaveBeenCalledTimes(1);
    expect(second.printEnd).toHaveBeenCalledTimes(1);
    expect(printer.getPrinterState().busy).toBe(false);
  });

  it("stops the batch and disconnects when the printer refuses to end a job", async () => {
    const task = printTask("first");
    task.printEnd.mockResolvedValue(false);
    mocks.newPrintTask.mockReturnValue(task);
    mocks.disconnect.mockImplementation(() =>
      mocks.isConnected.mockReturnValue(false),
    );
    await printer.connectPrinter();
    const confirmed = vi.fn();
    await expect(
      printer.printInventoryLabels(labels, settings, confirmed),
    ).rejects.toThrow(/Check the printer/);
    expect(confirmed).toHaveBeenCalledExactlyOnceWith(1);
    expect(mocks.newPrintTask).toHaveBeenCalledTimes(1);
    expect(mocks.disconnect).toHaveBeenCalledTimes(1);
    expect(printer.getPrinterState()).toEqual({
      connected: false,
      busy: false,
    });
  });
});
