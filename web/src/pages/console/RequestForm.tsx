// Request form. Inputs are uncontrolled (read on submit) so number fields keep the browser's
// validity.badInput; errors are React state: summary (focused, linked) + per-field messages.
import { useImperativeHandle, useRef, useState, type FormEvent, type InputHTMLAttributes, type ReactNode, type Ref } from "react";
import { flushSync } from "react-dom";
import { Droplets, ShieldAlert } from "lucide-react";
import { AiPromptChips } from "@/components/amicro/ai-prompt-chips";
import { TypingIndicator } from "@/components/amicro/typing-indicator";
import { api, errorMessage, newIdempotencyKey } from "@/lib/api";
import type { PageConfig } from "@/lib/config";
import { ITEMS, itemLabel } from "@/lib/format";
import type { DispatchResult, LatLng, SupplyItem } from "@/lib/types";
import { cn } from "@/lib/utils";
import { dispatchSummary } from "./changes";
import { btn, Eyebrow, hintCls, inputCls, panelCls } from "./ui";
import { itemId, MAX_NOTES, serverErrors, validate, type FieldError } from "./validation";

export interface FormHandle {
  /** A map click sets both fields and says what it replaced. */
  setLocation(p: LatLng): void;
}

interface Props {
  cfg: PageConfig;
  announce: (text: string) => void;
  addLog: (text: string) => void;
  onDispatched: (result: DispatchResult, summary: string) => Promise<void>;
  pendingCount: number;
  onReview: () => void;
  ref?: Ref<FormHandle>;
}

const LABELS: Record<string, string> = {
  "f-lat": "Latitude",
  "f-lng": "Longitude",
  ...Object.fromEntries(ITEMS.map((k) => [itemId(k), itemLabel(k)])),
  "f-priority": "Priority",
  "f-deadline": "Deadline (hours from now)",
  "f-notes": "Notes for the dispatcher (optional)",
};

/** Hints each field is always described by; an error id is put in front while invalid. */
const HINTS: Record<string, string> = {
  "f-lat": "loc-hint",
  "f-lng": "loc-hint",
  ...Object.fromEntries(ITEMS.map((k) => [itemId(k), "items-hint"])),
  "f-deadline": "deadline-hint",
  "f-notes": "notes-count",
};

const COUNT_STEPS = [50, 10, 0]; // screen readers hear the notes counter only at these points
const remaining = (left: number) => `${left} character${left === 1 ? "" : "s"} remaining`;

type Field = HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

export function RequestForm({ cfg, announce, addLog, onDispatched, pendingCount, onReview, ref }: Props) {
  const formRef = useRef<HTMLFormElement>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const busyRef = useRef(false);
  const idemKey = useRef<string | null>(null); // reused only when the last attempt got no response
  const countStep = useRef<number | null>(null);
  const [errors, setErrors] = useState<FieldError[]>([]);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [notesLeft, setNotesLeft] = useState(MAX_NOTES);
  const [notesLive, setNotesLive] = useState("");

  const field = (id: string) => formRef.current?.querySelector<Field>(`#${id}`) as Field;
  const firstError = (id: string) => errors.find((e) => e.id === id);

  /** Clear one field's error and summary entry (grouped errors clear together). */
  function clearField(id: string) {
    const group = firstError(id)?.group;
    const next = errors.filter((e) => e.id !== id && !(group && e.group === group));
    setErrors(next);
    if (!next.length) setStatus("");
  }

  function clearErrors() {
    setErrors([]);
    setStatus("");
  }

  function showErrors(list: FieldError[]) {
    flushSync(() => {
      setErrors(list);
      setStatus("Request not sent. Correct the problems listed above.");
    });
    summaryRef.current?.focus();
  }

  useImperativeHandle(ref, () => ({
    setLocation({ lat, lng }) {
      const latIn = field("f-lat") as HTMLInputElement;
      const lngIn = field("f-lng") as HTMLInputElement;
      const old = latIn.value && lngIn.value ? ` (replaced ${latIn.value}, ${lngIn.value})` : "";
      latIn.value = lat.toFixed(4);
      lngIn.value = lng.toFixed(4);
      const next = errors.filter((e) => e.id !== "f-lat" && e.id !== "f-lng");
      if (next.length !== errors.length) {
        setErrors(next);
        if (!next.length) setStatus("");
      }
      idemKey.current = null;
      announce(`Location set from map: ${latIn.value}, ${lngIn.value}${old}.`);
    },
  }));

  // Example requests fill the form; the operator still reviews and submits.
  const [[minLat, minLng], [maxLat, maxLng]] = cfg.regionBounds;
  const centre = { lat: (minLat + maxLat) / 2, lng: (minLng + maxLng) / 2 };
  const overLimit = cfg.autoApproveMaxUnits + 100;
  const examples: { id: string; label: string; items: Partial<Record<SupplyItem, number>>; priority: string; icon: ReactNode }[] = [
    { id: "routine", label: "Routine: water and food", items: { WATER: 120, FOOD: 80 }, priority: "MEDIUM", icon: <Droplets className="size-3.5" /> },
  ];
  if (overLimit <= 10_000) {
    examples.push({
      id: "large",
      label: `Large: ${overLimit.toLocaleString()} water (needs approval)`,
      items: { WATER: overLimit },
      priority: "HIGH",
      icon: <ShieldAlert className="size-3.5" />,
    });
  }

  function fillExample(id: string) {
    const ex = examples.find((e) => e.id === id);
    if (!ex) return;
    (field("f-lat") as HTMLInputElement).value = centre.lat.toFixed(4);
    (field("f-lng") as HTMLInputElement).value = centre.lng.toFixed(4);
    for (const code of ITEMS) (field(itemId(code)) as HTMLInputElement).value = String(ex.items[code] ?? "");
    (field("f-priority") as HTMLSelectElement).value = ex.priority;
    (field("f-deadline") as HTMLInputElement).value = "12";
    idemKey.current = null;
    clearErrors();
    announce(`Example filled: ${ex.label}. Review the fields, then submit.`);
  }

  function onInput(e: FormEvent<HTMLFormElement>) {
    idemKey.current = null; // any edit makes it a new submission: a stale key never replays a result
    const target = e.target as Field;
    if (target.getAttribute("aria-invalid") === "true") clearField(target.id);
    if (target.id === "f-notes") {
      const left = MAX_NOTES - target.value.length;
      setNotesLeft(left);
      const step = COUNT_STEPS.filter((s) => left <= s).at(-1) ?? null;
      if (step !== countStep.current && step !== null) setNotesLive(remaining(left));
      countStep.current = step;
    }
  }

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busyRef.current) return;
    const { errors: found, body } = validate(field, cfg.regionBounds);
    if (found.length) {
      showErrors(found);
      return;
    }
    clearErrors();
    busyRef.current = true;
    setBusy(true);
    setStatus("Submitting…");
    announce("Submitting request…");
    idemKey.current ||= newIdempotencyKey();
    const res = await api<DispatchResult & { detail?: { field?: string; message?: string }[] }>("/api/requests", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": idemKey.current },
    });
    if (res.status !== 0) idemKey.current = null; // got an answer (incl. idempotency_conflict)
    busyRef.current = false;
    setBusy(false);
    setStatus("");
    if (res.ok && res.data) {
      const summary = dispatchSummary(res.data);
      setStatus(summary);
      await onDispatched(res.data, summary);
      return;
    }
    const detail = res.data?.detail;
    if (res.status === 422 && Array.isArray(detail)) showErrors(serverErrors(detail));
    else showErrors([{ id: null, message: errorMessage(res) }]);
    addLog(`Request not sent: ${errorMessage(res)}`);
  }

  /** aria-describedby: the error first (while invalid), then the field's hint. */
  const describedBy = (id: string) => [firstError(id) ? `${id}-error` : "", HINTS[id] ?? ""].filter(Boolean).join(" ") || undefined;

  const fieldError = (id: string) => {
    const err = firstError(id);
    return (
      <p id={`${id}-error`} hidden={!err} className="m-0 mt-1.5 text-[13px] font-medium text-danger">
        {err && (
          <>
            <span className="sr-only">Error: </span>
            {err.message}
          </>
        )}
      </p>
    );
  };

  const numberInput = (id: string, name: string, extra: Partial<InputHTMLAttributes<HTMLInputElement>>) => (
    <input
      id={id}
      name={name}
      type="number"
      autoComplete="off"
      aria-invalid={firstError(id) ? true : undefined}
      aria-describedby={describedBy(id)}
      className={cn(inputCls, "font-mono tabular-nums")}
      {...extra}
    />
  );

  const label = (id: string, text = LABELS[id]) => (
    <label htmlFor={id} className="mb-1.5 block text-[13px] font-medium text-fg">
      {text}
    </label>
  );

  const reviewText = `Review ${pendingCount} order${pendingCount === 1 ? "" : "s"} awaiting approval`;

  return (
    <section aria-labelledby="request-heading" className={panelCls}>
      <Eyebrow>01 / request</Eyebrow>
      <h2 id="request-heading" tabIndex={-1} className="mt-1 mb-4 text-xl font-medium tracking-tight">
        Request relief supplies
      </h2>

      <div
        id="error-summary"
        ref={summaryRef}
        role="group"
        tabIndex={-1}
        aria-labelledby="error-summary-title"
        aria-describedby="error-list"
        hidden={!errors.length}
        className="mb-5 rounded-lg border-2 border-danger bg-danger-bg p-4"
      >
        <h3 id="error-summary-title" className="m-0 text-base font-medium text-fg">
          There is a problem
        </h3>
        <ul id="error-list" className="m-0 mt-2 list-disc space-y-1 pl-5 text-sm">
          {errors.map((err, i) => (
            <li key={`${err.id ?? "form"}-${i}`} data-field={err.id ?? undefined}>
              {err.id ? (
                <a
                  href={`#${err.id}`}
                  className="font-medium text-danger underline"
                  onClick={(e) => {
                    e.preventDefault(); // move focus, not just scroll
                    if (err.id) field(err.id)?.focus();
                  }}
                >
                  {`${LABELS[err.id] ?? "Request"}: ${err.message}`}
                </a>
              ) : (
                <span className="text-fg">{err.message}</span>
              )}
            </li>
          ))}
        </ul>
      </div>

      <form id="request-form" ref={formRef} noValidate onInput={onInput} onSubmit={onSubmit} className="flex flex-col gap-5">
        <p className={hintCls}>All fields are required unless marked optional</p>

        <AiPromptChips label="Example requests" chips={examples} onSelect={fillExample} />

        <fieldset className="m-0 min-w-0 border-0 p-0">
          <legend className="mb-1 p-0 text-sm font-medium">Delivery location</legend>
          <p className={cn(hintCls, "mb-3")} id="loc-hint">
            Decimal degrees. Operating region: latitude {minLat} to {maxLat}, longitude {minLng} to {maxLng}. You can
            also select a point on the map.
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="min-w-0">
              {label("f-lat")}
              {numberInput("f-lat", "lat", { inputMode: "decimal", step: "any", min: -90, max: 90, required: true })}
              {fieldError("f-lat")}
            </div>
            <div className="min-w-0">
              {label("f-lng")}
              {numberInput("f-lng", "lng", { inputMode: "decimal", step: "any", min: -180, max: 180, required: true })}
              {fieldError("f-lng")}
            </div>
          </div>
        </fieldset>

        <fieldset className="m-0 min-w-0 border-0 p-0">
          <legend className="mb-1 p-0 text-sm font-medium">Supplies needed (units)</legend>
          <p className={cn(hintCls, "mb-3")} id="items-hint">
            Whole numbers from 0 to 10,000. Leave blank for none. At least one item is required.
          </p>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {ITEMS.map((code) => (
              <div key={code} className="min-w-0">
                {label(itemId(code))}
                {numberInput(itemId(code), code, { inputMode: "numeric", step: 1, min: 0, max: 10_000 })}
                {fieldError(itemId(code))}
              </div>
            ))}
          </div>
        </fieldset>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="min-w-0">
            {label("f-priority")}
            <select
              id="f-priority"
              name="priority"
              defaultValue="MEDIUM"
              aria-invalid={firstError("f-priority") ? true : undefined}
              aria-describedby={describedBy("f-priority")}
              className={cn(inputCls, "h-[38px] py-0")}
            >
              <option value="LOW">Low</option>
              <option value="MEDIUM">Medium</option>
              <option value="HIGH">High</option>
              <option value="CRITICAL">Critical</option>
            </select>
            {fieldError("f-priority")}
          </div>
          <div className="min-w-0">
            {label("f-deadline")}
            {numberInput("f-deadline", "deadline_hours", { inputMode: "numeric", step: 1, min: 1, max: 72, defaultValue: 12, required: true })}
            <p className={cn(hintCls, "mt-1.5")} id="deadline-hint">
              1 to 72 hours
            </p>
            {fieldError("f-deadline")}
          </div>
        </div>

        <div>
          {label("f-notes")}
          <textarea
            id="f-notes"
            name="notes"
            rows={3}
            maxLength={MAX_NOTES}
            aria-invalid={firstError("f-notes") ? true : undefined}
            aria-describedby={describedBy("f-notes")}
            className={inputCls}
          />
          <p className={cn(hintCls, "mt-1.5")} id="notes-count">
            {remaining(notesLeft)}
          </p>
          <p className="sr-only" id="notes-count-live" aria-live="polite">
            {notesLive}
          </p>
          {fieldError("f-notes")}
        </div>

        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-5">
          <button type="submit" id="submit-btn" aria-disabled={busy || undefined} className={btn("primary")}>
            Submit request
          </button>
          {busy && <TypingIndicator />}
        </div>
        <p id="form-status" className="m-0 text-sm text-fg">
          <span id="form-status-text">{status}</span>{" "}
          <a
            href="#orders-table"
            id="review-link"
            hidden={pendingCount === 0}
            className="font-medium"
            onClick={(e) => {
              e.preventDefault();
              onReview();
            }}
          >
            {reviewText}
          </a>
        </p>
      </form>
    </section>
  );
}
