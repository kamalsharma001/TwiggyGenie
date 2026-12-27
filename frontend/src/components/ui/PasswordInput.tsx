import { useState } from "react";
import { Eye, EyeOff } from "lucide-react";

export function PasswordInput({
  min,
  placeholder,
  variant = "default",
}: {
  min: number;
  placeholder?: string;
  variant?: "default" | "auth";
}) {
  const [show, setShow] = useState(false);
  return (
    <span className={variant === "auth" ? "pw pw-auth" : "pw"}>
      <input
        id="password"
        name="password"
        type={show ? "text" : "password"}
        minLength={min}
        placeholder={placeholder}
        autoComplete={min >= 10 ? "new-password" : "current-password"}
        required
      />
      <button
        type="button"
        className="pw-toggle"
        aria-label={show ? "Hide password" : "Show password"}
        onClick={() => setShow((v) => !v)}
      >
        {show ? <EyeOff size={18} aria-hidden /> : <Eye size={18} aria-hidden />}
      </button>
    </span>
  );
}
