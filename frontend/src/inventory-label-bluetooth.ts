import {
  ConnectResult,
  ImageEncoder,
  LabelType,
  NiimbotBluetoothClient,
  PageColorType,
  PrinterModel,
  type AbstractPrintTask,
} from "@mmote/niimbluelib";
import {
  renderInventoryLabel,
  type InventoryLabelJob,
  type InventoryLabelLayout,
} from "./inventory-label";

const paperTypes = {
  gaps: LabelType.WithGaps,
  black: LabelType.Black,
  transparent: LabelType.Transparent,
};

export type InventoryPrinterSettings = InventoryLabelLayout & {
  paper: keyof typeof paperTypes;
  density: number;
};

const client = new NiimbotBluetoothClient();
client.setFetchRfidOnPrintEnd(false);
const listeners = new Set<() => void>();
let printerState = { connected: false, busy: false };

function updatePrinter(state: typeof printerState) {
  printerState = state;
  listeners.forEach((listener) => listener());
}

client.on("disconnect", () => {
  updatePrinter({ ...printerState, connected: false });
});

export function subscribeToPrinter(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getPrinterState() {
  return printerState;
}

export async function connectPrinter() {
  if (printerState.busy || printerState.connected) return;
  updatePrinter({ connected: false, busy: true });
  try {
    const { result } = await client.connect();
    if (
      !client.isConnected() ||
      result === ConnectResult.Disconnect ||
      result === ConnectResult.FirmwareErrors
    ) {
      throw new Error("The printer could not connect.");
    }
    const model = client.getModelMetadata()?.model;
    if (
      model !== PrinterModel.K3 &&
      model !== PrinterModel.K3_W &&
      model !== PrinterModel.K3_ITD
    ) {
      throw new Error("This printer must be a NIIMBOT K3 or K3_W.");
    }
    updatePrinter({ connected: true, busy: false });
  } catch (error) {
    await client.disconnect();
    updatePrinter({ connected: false, busy: false });
    if (
      error instanceof Error &&
      error.message === "This printer must be a NIIMBOT K3 or K3_W."
    )
      throw error;
    throw new Error("The printer could not connect.", { cause: error });
  }
}

async function waitForLabel(task: AbstractPrintTask) {
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      task.waitForFinished(),
      new Promise<never>((_, reject) => {
        timeout = setTimeout(
          () => reject(new Error("Printer status timed out")),
          30_000,
        );
      }),
    ]);
  } finally {
    clearTimeout(timeout);
    client.protocol.cancelStatusPoll();
    client.protocol.setDefaultPacketTimeout();
  }
}

export async function printInventoryLabels(
  labels: InventoryLabelJob[],
  settings: InventoryPrinterSettings,
  onComplete: (count: number) => void,
) {
  if (printerState.busy || !printerState.connected) {
    throw new Error("The printer disconnected.");
  }
  updatePrinter({ ...printerState, busy: true });
  client.stopHeartbeat();
  try {
    for (const [index, label] of labels.entries()) {
      const canvas = await renderInventoryLabel(
        label.barcode,
        settings,
        label.details,
      );
      const image = ImageEncoder.encodeCanvas(
        canvas,
        PageColorType.SingleColor,
        "top",
      );
      // Match NiimBlue's automatically selected task and its default fallback.
      const task = client.protocol.newPrintTask(
        client.getPrintTaskType() ?? "B1",
        {
          totalPages: 1,
          labelType: paperTypes[settings.paper],
          density: settings.density,
          speed: 1,
        },
      );
      try {
        await task.printInit();
        await task.printPage(image, 1);
        await task.waitForPageFinished();
        await waitForLabel(task);
        onComplete(index + 1);
      } finally {
        try {
          if (!client.isConnected() || !(await task.printEnd())) {
            throw new Error("Printer did not close the label job");
          }
        } catch (error) {
          await client.disconnect();
          throw error;
        }
      }
    }
  } catch (error) {
    // A lost acknowledgement can occur after paper has fed. Never resend here.
    throw new Error(
      "Printing stopped. Check the printer before printing again.",
      { cause: error },
    );
  } finally {
    const connected = client.isConnected();
    if (connected) client.startHeartbeat();
    updatePrinter({ connected, busy: false });
  }
}
