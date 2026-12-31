#!/usr/bin/env python3
"""
Simple video downloader with GUI.
Dependencies: requests   →  pip install requests
"""
import os
import sys
import threading
from urllib.parse import urlparse, unquote

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

try:
    import requests
except ImportError:
    sys.exit("Install requests first:  pip install requests")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")


class App:
    def __init__(self, root):
        self.root = root
        root.title("Video Downloader")
        root.geometry("780x580")

        self.cancel_event = threading.Event()
        self.worker = None

        self._build_ui()

    # ============================================================
    # UI
    # ============================================================
    def _build_ui(self):
        pad = {'padx': 8, 'pady': 4}
        frm = ttk.Frame(self.root)
        frm.pack(fill='both', expand=True, **pad)

        # --- URL ---
        ttk.Label(frm, text="Video URL:").grid(row=0, column=0, sticky='w')
        self.url_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.url_var, width=84).grid(
            row=0, column=1, columnspan=3, sticky='we', **pad)

        # --- Save folder ---
        ttk.Label(frm, text="Save to:").grid(row=1, column=0, sticky='w')
        self.folder_var = tk.StringVar(value=os.path.expanduser("~/Downloads"))
        ttk.Entry(frm, textvariable=self.folder_var, width=64).grid(
            row=1, column=1, columnspan=2, sticky='we', **pad)
        ttk.Button(frm, text="Browse…", command=self._pick_folder).grid(
            row=1, column=3, sticky='w', **pad)

        # --- Filename override ---
        ttk.Label(frm, text="Filename (blank = auto):").grid(row=2, column=0, sticky='w')
        self.name_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.name_var, width=64).grid(
            row=2, column=1, columnspan=3, sticky='we', **pad)

        # --- Referer ---
        ttk.Label(frm, text="Referer (optional):").grid(row=3, column=0, sticky='w')
        self.ref_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.ref_var, width=84).grid(
            row=3, column=1, columnspan=3, sticky='we', **pad)

        # --- Cookie ---
        ttk.Label(frm, text="Cookie (optional):").grid(row=4, column=0, sticky='w')
        self.cookie_var = tk.StringVar()
        ttk.Entry(frm, textvariable=self.cookie_var, width=84, show='•').grid(
            row=4, column=1, columnspan=3, sticky='we', **pad)

        # --- Resume ---
        self.resume_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(frm, text="Resume if partial file exists",
                        variable=self.resume_var).grid(
            row=5, column=1, sticky='w', **pad)

        # --- Progress bar ---
        self.prog = ttk.Progressbar(frm, mode='determinate', length=600)
        self.prog.grid(row=6, column=0, columnspan=4, sticky='we', **pad)

        # --- Status line ---
        self.status_var = tk.StringVar(value="Paste a URL and click Download.")
        ttk.Label(frm, textvariable=self.status_var,
                  foreground='#333').grid(
            row=7, column=0, columnspan=4, sticky='w', **pad)

        # --- Buttons ---
        bar = ttk.Frame(frm)
        bar.grid(row=8, column=0, columnspan=4, sticky='we', **pad)
        self.dl_btn = ttk.Button(bar, text="Download", command=self._on_download)
        self.dl_btn.pack(side='left')
        self.cancel_btn = ttk.Button(bar, text="Cancel",
                                     command=self._on_cancel, state='disabled')
        self.cancel_btn.pack(side='left', padx=8)
        ttk.Button(bar, text="Probe URL", command=self._on_probe).pack(
            side='left', padx=8)
        ttk.Button(bar, text="Open folder",
                   command=self._open_folder).pack(side='left', padx=8)

        # --- Log ---
        ttk.Label(frm, text="Log:").grid(row=9, column=0, sticky='nw', **pad)
        self.log = scrolledtext.ScrolledText(
            frm, height=10, width=90, font=('Consolas', 9))
        self.log.grid(row=9, column=1, columnspan=3, sticky='nsew', **pad)
        frm.rowconfigure(9, weight=1)
        frm.columnconfigure(1, weight=1)

    # ============================================================
    # Helpers
    # ============================================================
    def _pick_folder(self):
        d = filedialog.askdirectory(initialdir=self.folder_var.get() or ".")
        if d:
            self.folder_var.set(d)

    def _open_folder(self):
        p = self.folder_var.get()
        if os.path.isdir(p):
            if sys.platform.startswith("win"):
                os.startfile(p)
            elif sys.platform == "darwin":
                os.system(f'open "{p}"')
            else:
                os.system(f'xdg-open "{p}"')

    def _log(self, msg):
        self.log.insert('end', msg + '\n')
        self.log.see('end')

    def _set_status(self, msg):
        self.status_var.set(msg)

    def _headers(self):
        h = {"User-Agent": UA, "Accept": "*/*"}
        if self.ref_var.get().strip():
            h["Referer"] = self.ref_var.get().strip()
        if self.cookie_var.get().strip():
            h["Cookie"] = self.cookie_var.get().strip()
        return h

    # ============================================================
    # Probe (HEAD)
    # ============================================================
    def _on_probe(self):
        url = self.url_var.get().strip()
        if not url:
            return messagebox.showwarning("Missing URL", "Paste a URL first.")
        threading.Thread(target=self._probe_worker, args=(url,), daemon=True).start()

    def _probe_worker(self, url):
        try:
            self._log(f"Probing {url[:80]}…")
            r = requests.head(url, headers=self._headers(),
                              allow_redirects=True, timeout=15)
            size = int(r.headers.get("Content-Length", 0))
            self._log(f"  Status:       {r.status_code}")
            self._log(f"  Content-Type: {r.headers.get('Content-Type', '?')}")
            self._log(f"  Size:         {size/1048576:.1f} MB" if size
                      else "  Size:         unknown")
            self._set_status(
                f"HEAD {r.status_code} — {size/1048576:.1f} MB" if size
                else f"HEAD {r.status_code}")
        except Exception as e:
            self._log(f"Probe failed: {e}")
            self._set_status(f"Probe failed: {e}")

    # ============================================================
    # Download
    # ============================================================
    def _on_download(self):
        url = self.url_var.get().strip()
        if not url:
            return messagebox.showwarning("Missing URL", "Paste a URL first.")
        folder = self.folder_var.get().strip()
        if not folder:
            return messagebox.showwarning("Missing folder", "Pick an output folder.")
        os.makedirs(folder, exist_ok=True)

        self.cancel_event.clear()
        self.dl_btn.config(state='disabled')
        self.cancel_btn.config(state='normal')
        self.prog['value'] = 0
        self.log.delete('1.0', 'end')

        self.worker = threading.Thread(
            target=self._download_worker,
            args=(url, folder,
                  self.name_var.get().strip(),
                  self._headers(),
                  self.resume_var.get()),
            daemon=True,
        )
        self.worker.start()

    def _on_cancel(self):
        self.cancel_event.set()
        self._log("Cancel requested…")
        self._set_status("Cancelling…")

    def _download_worker(self, url, folder, name, headers, resume):
        try:
            # Decide output path
            if name:
                out = os.path.join(folder, name)
            else:
                base = unquote(os.path.basename(urlparse(url).path)) or "video"
                if not base.lower().endswith(('.mp4', '.webm', '.mkv',
                                              '.m4v', '.mov', '.flv')):
                    base += '.mp4'
                out = os.path.join(folder, base)

            # Resume support
            pos = 0
            if resume and os.path.exists(out):
                pos = os.path.getsize(out)
                if pos:
                    headers["Range"] = f"bytes={pos}-"
                    self._log(f"Resuming at {pos/1048576:.1f} MB")

            with requests.get(url, headers=headers, stream=True, timeout=60) as r:
                if r.status_code >= 400:
                    self._log(f"HTTP {r.status_code} — the signed URL is likely "
                              "expired. Reload the page in your browser, grab a "
                              "fresh URL, then retry.")
                    self._set_status(f"HTTP {r.status_code}")
                    return

                actual = int(r.headers.get("Content-Length", 0))

                if pos and r.status_code == 206:
                    # Server honoured our Range request
                    total = actual + pos
                    mode = 'ab'
                elif pos and r.status_code == 200:
                    # Server ignored the Range — start over
                    self._log("Server ignored Range — restarting from scratch.")
                    pos = 0
                    total = actual
                    mode = 'wb'
                else:
                    total = actual
                    mode = 'wb'

                self._log(f"Saving to: {out}")
                if total:
                    self._log(f"Total: {total/1048576:.1f} MB")

                done = pos
                last_ui = 0
                chunk = 1 << 20  # 1 MB

                with open(out, mode) as f:
                    for block in r.iter_content(chunk_size=chunk):
                        if self.cancel_event.is_set():
                            self._log(f"Cancelled at {done/1048576:.1f} MB "
                                      "— partial file kept for resume.")
                            self._set_status("Cancelled.")
                            return
                        if not block:
                            continue
                        f.write(block)
                        done += len(block)

                        # Throttle UI updates (roughly 10 per second)
                        if total and (done - last_ui > total // 100 or done == total):
                            pct = done / total * 100
                            self.root.after(0, self._update_progress,
                                            pct, done, total)
                            last_ui = done

            final = os.path.getsize(out)
            self._log(f"✓ Done: {out} ({final/1048576:.1f} MB)")
            self._set_status("Download complete.")
            self.root.after(0, lambda: messagebox.showinfo(
                "Done", f"Saved to:\n{out}"))

        except requests.exceptions.RequestException as e:
            self._log(f"Network error: {e}")
            self._set_status(f"Network error: {e}")
        except Exception as e:
            self._log(f"Error: {e}")
            self._set_status(f"Error: {e}")
        finally:
            self.root.after(0, self._reset_buttons)

    def _update_progress(self, pct, done, total):
        self.prog['value'] = pct
        self._set_status(
            f"{pct:5.1f}%  —  {done/1048576:.1f} / {total/1048576:.1f} MB")

    def _reset_buttons(self):
        self.dl_btn.config(state='normal')
        self.cancel_btn.config(state='disabled')


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()