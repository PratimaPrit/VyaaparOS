import { useEffect, useRef, useState } from "react";
import { Download, ExternalLink, X } from "lucide-react";
import { authHeaders } from "./api";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

export function InvoicePreview({
  id,
  onClose,
}: {
  id: string;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pages = useRef<HTMLDivElement>(null);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    const controller = new AbortController();
    let objectUrl = "";
    let task: import("pdfjs-dist").PDFDocumentLoadingTask | undefined;
    async function load() {
      const response = await fetch(
        "/api/invoices/" + encodeURIComponent(id) + "/pdf",
        {
          headers: { ...(await authHeaders()), Accept: "application/json" },
          signal: controller.signal,
        },
      );
      if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(detail.detail || "Could not load this invoice.");
      }
      const { pdf: encoded } = await response.json();
      const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
      const pdf = new Blob([bytes], {type: "application/pdf"});
      if (controller.signal.aborted) return;
      objectUrl = URL.createObjectURL(pdf);
      setUrl(objectUrl);
      const pdfjs = await import("pdfjs-dist");
      if (controller.signal.aborted) return;
      pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
      task = pdfjs.getDocument({ data: bytes, useSystemFonts: true });
      const doc = await task.promise;
      for (let i = 1; i <= doc.numPages; i++) {
        const page = await doc.getPage(i);
        if (controller.signal.aborted) return;
        const canvas = document.createElement("canvas");
        const viewport = page.getViewport({ scale: 2 });
        canvas.width = viewport.width;
        canvas.height = viewport.height;
        canvas.setAttribute("role", "img");
        canvas.setAttribute("aria-label", "Invoice " + id + ", page " + i);
        await page.render({ canvas, viewport }).promise;
        if (controller.signal.aborted) return;
        pages.current?.appendChild(canvas);
        setReady(true);
      }
    }
    load().catch((e) => {
      if (!controller.signal.aborted) setError(e.message);
    });
    return () => {
      controller.abort();
      void task?.destroy();
      pages.current?.replaceChildren();
      element.close();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [id]);

  return (
    <dialog
      ref={dialog}
      className="invoice-preview"
      aria-labelledby="invoice-title"
      onClose={onClose}
    >
      <div className="invoice-toolbar">
        <h2 id="invoice-title">Invoice {id}</h2>
        {url && (
          <>
            <a className="link" href={url} target="_blank" rel="noreferrer">
              <ExternalLink size={16} /> Open PDF
            </a>
            <a className="link" href={url} download={id + ".pdf"}>
              <Download size={16} /> Download
            </a>
          </>
        )}
        <button autoFocus aria-label="Close invoice" onClick={() => dialog.current?.close()}>
          <X size={18} />
        </button>
      </div>
      {error ? (
        <p className="error" role="alert">
          {error}
        </p>
      ) : !ready && (
        <p role="status">Loading invoice…</p>
      )}
      <div className="invoice-pages" ref={pages} />
    </dialog>
  );
}
