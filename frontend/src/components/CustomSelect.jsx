import { useEffect, useId, useRef, useState } from "react";

export default function CustomSelect({
  id,
  label,
  value,
  options = [],
  onChange,
  disabled = false,
}) {
  const generatedId = useId();
  const controlId = id || generatedId;
  const listId = `${controlId}-options`;
  const rootRef = useRef(null);
  const triggerRef = useRef(null);

  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);

  const selectedIndex = options.findIndex(
    (option) => option.value === value
  );

  const selected = options[selectedIndex];

  useEffect(() => {
    if (!open) return;

    function handleOutside(event) {
      if (!rootRef.current?.contains(event.target)) {
        setOpen(false);
      }
    }

    document.addEventListener("pointerdown", handleOutside);

    return () => {
      document.removeEventListener("pointerdown", handleOutside);
    };
  }, [open]);

  useEffect(() => {
    if (open) {
      document
        .getElementById(`${listId}-${activeIndex}`)
        ?.scrollIntoView({ block: "nearest" });
    }
  }, [open, activeIndex, listId]);

  function openMenu() {
    setActiveIndex(Math.max(0, selectedIndex));
    setOpen(true);
  }

  function selectOption(index) {
    const option = options[index];
    if (!option) return;

    onChange(option.value);
    setOpen(false);
    triggerRef.current?.focus({ preventScroll: true });
  }

  function handleKeyDown(event) {
    if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      return;
    }

    if (event.key === "Tab") {
      setOpen(false);
      return;
    }

    if (["ArrowDown", "ArrowUp"].includes(event.key)) {
      event.preventDefault();

      if (!open) {
        openMenu();
        return;
      }

      const direction = event.key === "ArrowDown" ? 1 : -1;

      setActiveIndex((index) =>
        Math.max(0, Math.min(options.length - 1, index + direction))
      );
      return;
    }

    if (open && ["Home", "End"].includes(event.key)) {
      event.preventDefault();
      setActiveIndex(event.key === "Home" ? 0 : options.length - 1);
      return;
    }

    if (["Enter", " "].includes(event.key)) {
      event.preventDefault();

      if (open) {
        selectOption(activeIndex);
      } else {
        openMenu();
      }
    }
  }

  return (
    <div
      className="custom-select"
      ref={rootRef}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          setOpen(false);
        }
      }}
    >
      <span
        id={`${controlId}-label`}
        className="custom-select-label"
      >
        {label}
      </span>

      <button
        ref={triggerRef}
        id={controlId}
        type="button"
        role="combobox"
        aria-labelledby={`${controlId}-label ${controlId}-value`}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={
          open && options.length
            ? `${listId}-${activeIndex}`
            : undefined
        }
        disabled={disabled || !options.length}
        className={`custom-select-trigger${open ? " is-open" : ""}`}
        onClick={() => open ? setOpen(false) : openMenu()}
        onKeyDown={handleKeyDown}
      >
        <span id={`${controlId}-value`}>
          {selected?.label || "Seleziona"}
        </span>

        <svg
          className="custom-select-chevron"
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>

      {open && (
        <div
          id={listId}
          role="listbox"
          aria-labelledby={`${controlId}-label`}
          className="custom-select-menu"
        >
          {options.map((option, index) => (
            <div
              key={option.value}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={option.value === value}
              className={[
                "custom-select-option",
                option.value === value ? "is-selected" : "",
                index === activeIndex ? "is-highlighted" : "",
              ].filter(Boolean).join(" ")}
              onPointerMove={() => setActiveIndex(index)}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => selectOption(index)}
            >
              <span>{option.label}</span>

              {option.value === value && (
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="m5 12 4 4L19 6" />
                </svg>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
