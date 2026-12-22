import { useEffect, useId, useRef, useState } from "react";

export default function MovementTypeSelect({ label, disabled, onChange }) {
  const [open, setOpen] = useState(false);
  const wrapper = useRef(null);
  const trigger = useRef(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;

    function closeOutside(event) {
      if (!wrapper.current?.contains(event.target)) {
        setOpen(false);
      }
    }

    function closeOnEscape(event) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }

    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("keydown", closeOnEscape);

    return () => {
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [open]);

  return (
    <div
      ref={wrapper}
      className="invoice-category-dropdown-wrapper bank-type-picker"
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          setOpen(false);
        }
      }}
    >
      <button
        ref={trigger}
        type="button"
        disabled={disabled}
        aria-label={label}
        aria-expanded={open}
        aria-controls={id}
        className={`invoice-category-dropdown-btn ${open ? "open" : ""}`}
        onClick={() => setOpen(value => !value)}
      >
        <span className="invoice-category-dropdown-btn-label">
          Seleziona tipo
        </span>
        <span
          className="invoice-category-dropdown-btn-arrow"
          aria-hidden="true"
        >▼</span>
      </button>

      <div
        id={id}
        hidden={!open}
        role="group"
        aria-label={label}
        className="invoice-category-popover-menu bank-type-menu"
      >
        {[["in", "Entrata"], ["out", "Uscita"]].map(([value, text]) => (
          <button
            key={value}
            type="button"
            disabled={disabled}
            onClick={() => {
              setOpen(false);
              trigger.current?.focus();
              onChange(value);
            }}
          >
            {text}
          </button>
        ))}
      </div>
    </div>
  );
}
