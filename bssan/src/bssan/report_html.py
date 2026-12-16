"""Clipboard handoff from standalone BSSan HTML reports to bssan explore."""

from __future__ import annotations

from html import escape
from pathlib import Path


def replay_notice(report_path: Path | None) -> str:
    # Hosted and embedded copies may have no local file URL.
    path = escape(str(report_path or ""), quote=True)
    return f"""<div id="replayNotice" role="status" data-report="{path}" hidden>
  <span></span><input aria-label="BSSan CLI command" readonly hidden>
</div>"""


REPLAY_CSS = """
#replayNotice {
  position: fixed; z-index: 100; bottom: 12px; left: 50%; transform: translateX(-50%);
  max-width: calc(100% - 24px); padding: 6px 10px; font: 12px/1.5 system-ui, sans-serif;
  color: var(--ink); background: var(--field); border: 1px solid var(--line); border-radius: 5px;
  pointer-events: none;
}
#replayNotice input {
  display: block; width: min(480px, 80vw); margin-top: 4px; padding: 4px;
  background: var(--sheet); color: var(--blue); font: 12px monospace; pointer-events: auto;
}
#replayNotice[hidden], #replayNotice input[hidden] { display: none; }
"""


REPLAY_JS = r"""
(() => {
  const notice = document.getElementById('replayNotice');
  const message = notice.querySelector('span');
  const field = notice.querySelector('input');
  let timer, revision = 0;

  function reportPath(view) {
    // Prefer the file actually open, even if it has been renamed or moved.
    if (location.protocol === 'file:') {
      const path = decodeURIComponent(location.pathname);
      return location.hostname ? '//' + location.hostname + path : path.replace(/^\/([A-Za-z]:\/)/, '$1');
    }
    const name = /^https?:$/.test(location.protocol) && location.pathname.split('/').pop();
    return notice.dataset.report || (name && decodeURIComponent(name)) || view + '.html';
  }

  function command(state) {
    // Keep only restore inputs. Counts, paths and other computed data stay in the report.
    const keys = ['version', 'view', 'theme', 'mode', 'selected', 'selectedIds', 'segment', 'selectedSegments', 'size',
                  'scale', 'display', 'layout', 'rank', 'scope', 'sink', 'camera', 'canvas'];
    // Keep quotes in C++ IDs inside the JSON string, even when pasted into a shell.
    const json = JSON.stringify(state, keys.concat('x', 'y', 'k', 'width', 'height'))
      .replace(/['\u2018-\u201b]/g, c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));
    let path = reportPath(state.view);
    if (path.startsWith('-')) path = './' + path;
    const quoted = navigator.platform.startsWith('Win')
      ? path.replace(/['\u2018-\u201b]/g, "''") : path.replaceAll("'", "'\\''");
    const w = Math.max(320, Math.min(4096, innerWidth));
    const h = Math.max(660, Math.min(4096, innerHeight));
    return "bssan explore '" + quoted + "' --replay '" + json + "' --viewport " + w + 'x' + h;
  }

  field.onclick = () => field.select();
  field.onblur = () => { notice.hidden = true; };
  field.onkeydown = e => {
    e.stopPropagation();
    if (e.key === 'Escape') field.blur();
  };

  async function copy(state) {
    const id = ++revision;
    const text = command(state);
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      if (id !== revision) return;
      // Local files and embedded viewers can restrict clipboard writes.
      const previous = document.activeElement;
      message.textContent = 'Copy this command';
      field.value = text;
      notice.hidden = field.hidden = false;
      field.focus({preventScroll: true});
      field.select();
      try {
        if (!document.execCommand('copy')) return;
      } catch {
        return;
      }
      previous?.focus({preventScroll: true});
    }
    if (id !== revision) return;
    field.hidden = true;
    message.textContent = 'CLI command copied';
    notice.hidden = false;
    timer = setTimeout(() => { notice.hidden = true; }, 1400);
  }

  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.isComposing || e.repeat || e.altKey || e.shiftKey ||
        !(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== 'c') return;
    // Let the browser copy text normally, including the manual fallback above.
    if (e.target.isContentEditable || e.target.closest?.('input, textarea, select') ||
        !window.getSelection().isCollapsed) return;
    const state = window.bssanView.observe();
    if (state.selected == null && state.segment == null && state.sink == null) return;
    e.preventDefault();
    copy(state);
  });
})();
"""
