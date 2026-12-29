"""Header shortcut for Streamlit's native light and dark appearance options."""
from __future__ import annotations

import streamlit as st


_THEME_PICKER = st.components.v2.component(
    "tokenwise_appearance",
    html="""
    <div class="appearance" role="group" aria-label="Appearance">
      <button type="button" data-mode="Light" aria-label="Light theme" title="Light theme" aria-pressed="false">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true">
          <circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>
        </svg>
      </button>
      <button type="button" data-mode="Dark" aria-label="Dark theme" title="Dark theme" aria-pressed="false">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M20.7 15.3A9.5 9.5 0 0 1 8.7 3.3 9.5 9.5 0 1 0 20.7 15.3Z"/>
        </svg>
      </button>
    </div>
    <span class="message" role="status"></span>
    """,
    css="""
    .appearance { display: flex; width: max-content; margin-left: auto; border: 1px solid var(--st-border-color); border-radius: .4rem; padding: 2px; gap: 2px; }
    button { display: grid; place-items: center; width: 36px; height: 34px; padding: 0; background: transparent; color: var(--st-text-color); border: 0; border-radius: .3rem; cursor: pointer; }
    button:hover { background: var(--st-secondary-background-color); }
    button[aria-pressed=true] { background: var(--st-secondary-background-color); color: var(--st-primary-color); }
    button:focus-visible { outline: 2px solid var(--st-primary-color); outline-offset: -2px; }
    .message { display: block; font-size: .75rem; color: var(--st-text-color); text-align: right; }
    """,
    js="""
    export default function ({parentElement}) {
      const buttons = Array.from(parentElement.querySelectorAll("[data-mode]"));
      const status = parentElement.querySelector(".message");
      const background = getComputedStyle(parentElement.host ?? parentElement)
        .getPropertyValue("--st-background-color").trim().toLowerCase();
      const dark = background === "#000000" || background === "rgb(0, 0, 0)";
      const indicate = mode => buttons.forEach(button => button.setAttribute("aria-pressed", String(button.dataset.mode === mode)));
      indicate(dark ? "Dark" : "Light");
      // Streamlit exposes its appearance settings through a native menu, but
      // has no public Python setter for the active client theme. Delegate to
      // the accessible menu controls so filters and the session stay intact.
      for (const button of buttons) {
        button.onclick = async () => {
          const menu = document.querySelector('button[aria-label="Main menu"], button[title="Main menu"]');
          if (!menu) {
            status.textContent = "Choose appearance in the main menu.";
            return;
          }
          if (!document.querySelector('[role="menuitemradio"]')) menu.click();
          for (let frame = 0; frame < 30; frame++) {
            const option = Array.from(document.querySelectorAll('[role="menuitemradio"]'))
              .find(item => item.getAttribute("aria-label") === button.dataset.mode ||
                Array.from(item.childNodes).some(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim() === button.dataset.mode));
            if (option) {
              option.click();
              indicate(button.dataset.mode);
              status.textContent = "";
              if (menu.getAttribute("aria-expanded") === "true") menu.click();
              button.focus();
              return;
            }
            await new Promise(requestAnimationFrame);
          }
          status.textContent = "Choose appearance in the main menu.";
        };
      }
    }
    """,
)


def render_theme_picker() -> None:
    """Show compact icons that operate Streamlit's native appearance setting."""
    _THEME_PICKER(key="appearance_picker")
