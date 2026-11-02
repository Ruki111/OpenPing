import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import { ChevronDownIcon, CheckIcon, EyeIcon, EyeOffIcon, SearchIcon } from "lucide-react";
import { Popover } from "radix-ui";
import { useEffect, useRef, useState } from "react";

import { API } from "@/lib/api";
import { redirectIfSignedIn } from "@/lib/auth";
import { COUNTRIES, type Country } from "@/lib/countries";
import { AuthLayout, authInput, authLabel, authLink, authPrimary, authSecondary } from "@/components/auth-layout";

export const Route = createFileRoute("/signup")({
  // Sign-in pages stay out of search results.
  head: () => ({ meta: [{ title: "Create account · OpenPing" }, { name: "robots", content: "noindex" }] }),
  beforeLoad: redirectIfSignedIn,
  component: SignupPage,
});

function SignupPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<1 | 2>(1);
  const [showPassword, setShowPassword] = useState(false);
  const [form, setForm] = useState({
    first_name: "",
    last_name: "",
    email: "",
    password: "",
    org_name: "",
    phone_country: "",
    phone_number: "",
    address_country: "",
    address_postal_code: "",
    address_line_1: "",
  });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [verifyEmail, setVerifyEmail] = useState(false);

  const set = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((prev) => ({ ...prev, [key]: e.target.value }));
  const phoneCountry = COUNTRIES.find((c) => c.iso === form.phone_country);

  // Each picker prefills the other, but never over one the user chose themselves:
  // a phone from one country and an address in another is normal.
  const [picked, setPicked] = useState({ phone: false, address: false });

  function pickPhoneCountry(c: Country) {
    setPicked((p) => ({ ...p, phone: true }));
    setForm((prev) => ({ ...prev, phone_country: c.iso, address_country: picked.address ? prev.address_country : c.name }));
  }

  function pickAddressCountry(c: Country) {
    setPicked((p) => ({ ...p, address: true }));
    setForm((prev) => ({ ...prev, address_country: c.name, phone_country: picked.phone ? prev.phone_country : c.iso }));
  }

  function goBack() {
    setError("");
    setStep(1);
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");

    if (step === 1) {
      setStep(2);
      return;
    }

    if (!form.phone_country || !form.address_country) {
      setError("Choose your phone country and address country.");
      return;
    }
    setLoading(true);
    try {
      const signupRes = await fetch(`${API}/auth/admin-signup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({
          first_name: form.first_name,
          last_name: form.last_name,
          email: form.email,
          password: form.password,
          org_name: form.org_name,
          phone: {
            country_code: phoneCountry?.dial ?? "",
            number: form.phone_number,
          },
          address: {
            country: form.address_country,
            postal_code: form.address_postal_code,
            address_line_1: form.address_line_1,
          },
        }),
      });
      if (!signupRes.ok) {
        const data = await signupRes.json().catch(() => ({}));
        setError(data.detail ?? "Could not create your account. Try again.");
        return;
      }

      // Production signup creates no session until the email magic link is opened.
      const signup = await signupRes.json().catch(() => ({}));
      if (signup.verification_required) {
        setVerifyEmail(true);
        return;
      }

      // Signup sets no cookie; log in to establish the session.
      const loginRes = await fetch(`${API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ email: form.email, password: form.password }),
      });
      if (!loginRes.ok) {
        navigate({ to: "/login" });
        return;
      }
      navigate({ to: "/dashboard" });
    } catch {
      setError("Could not reach the server");
    } finally {
      setLoading(false);
    }
  }

  if (verifyEmail) {
    return (
      <AuthLayout
        title="Check your email"
        subtitle={<>We sent a verification link to <b className="font-semibold text-[var(--op-ink)]">{form.email}</b>. Open it to finish creating your account. The link expires in one hour.</>}
      >
        <Link to="/login" className={authLink}>
          Back to sign in
        </Link>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title={step === 1 ? "Create your account" : "How we reach you"}
      subtitle={
        step === 1
          ? "A couple of short steps — then you’re in."
          : "Used to set up your WhatsApp workspace and contact you if needed."
      }
      wide
    >
      <StepProgress step={step} />
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        {step === 1 ? (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="First name" autoComplete="given-name" value={form.first_name} onChange={set("first_name")} />
              <Field label="Last name" autoComplete="family-name" value={form.last_name} onChange={set("last_name")} />
            </div>
            <Field label="Email" type="email" autoComplete="email" value={form.email} onChange={set("email")} />
            <PasswordField
              value={form.password}
              onChange={set("password")}
              show={showPassword}
              onToggle={() => setShowPassword((v) => !v)}
            />
            <Field label="Business name" autoComplete="organization" value={form.org_name} onChange={set("org_name")} />
          </>
        ) : (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-[7.5rem_1fr]">
              <CountryPicker
                label="Country / code"
                selected={phoneCountry}
                onPick={pickPhoneCountry}
                show={(c) => <><span className="tabular-nums">+{c.dial}</span> <span className="text-[var(--op-muted)]">{c.iso}</span></>}
              />
              <Field label="Phone number" type="tel" autoComplete="tel-national" value={form.phone_number} onChange={set("phone_number")} />
            </div>
            <Field label="Street address" autoComplete="address-line1" value={form.address_line_1} onChange={set("address_line_1")} />
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <CountryPicker
                label="Country"
                selected={COUNTRIES.find((c) => c.name === form.address_country)}
                onPick={pickAddressCountry}
                show={(c) => c.name}
                hideDial
              />
              <Field label="ZIP / postal code" autoComplete="postal-code" value={form.address_postal_code} onChange={set("address_postal_code")} />
            </div>
          </>
        )}

        {error && <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3 py-2 text-sm text-[var(--op-bad)]">{error}</p>}

        {step === 1 ? (
          <button type="submit" className={`${authPrimary} mt-2`}>
            Continue
          </button>
        ) : (
          <div className="mt-2 flex flex-col gap-2.5 sm:flex-row-reverse">
            <button type="submit" className={authPrimary} disabled={loading}>
              {loading ? "Creating account…" : "Create account"}
            </button>
            <button type="button" className={authSecondary} onClick={goBack} disabled={loading}>
              Back
            </button>
          </div>
        )}

        <p className="m-0 mt-2 text-center text-sm text-[var(--op-muted)]">
          Already have an account?{" "}
          <Link to="/login" className={authLink}>
            Sign in
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}

function StepProgress({ step }: { step: 1 | 2 }) {
  return (
    <div className="mb-6">
      <div className="flex items-center justify-between gap-3 text-xs font-medium text-[var(--op-muted)]">
        <span>Step {step} of 2</span>
        <span>{step === 1 ? "Your account" : "Contact details"}</span>
      </div>
      <div className="mt-2 h-1 overflow-hidden rounded-full bg-[var(--op-line-3)]" aria-hidden="true">
        <div
          className="h-full rounded-full bg-[#C2410C] transition-[width] duration-200 ease-out"
          style={{ width: step === 1 ? "50%" : "100%" }}
        />
      </div>
    </div>
  );
}

function Field({ label, ...input }: { label: string } & React.ComponentProps<"input">) {
  return (
    // Align inputs across grid rows even when labels wrap.
    <label className={`${authLabel} h-full`}>
      <span className="leading-tight">{label}</span>
      <input required className={`${authInput} mt-auto`} {...input} />
    </label>
  );
}

function PasswordField({
  value,
  onChange,
  show,
  onToggle,
}: {
  value: string;
  onChange: (e: React.ChangeEvent<HTMLInputElement>) => void;
  show: boolean;
  onToggle: () => void;
}) {
  const id = "signup-password";
  return (
    <div className={authLabel}>
      <label htmlFor={id} className="leading-tight">Password</label>
      <div className="relative mt-auto">
        <input
          id={id}
          required
          type={show ? "text" : "password"}
          autoComplete="new-password"
          value={value}
          onChange={onChange}
          className={`${authInput} pr-11`}
        />
        <button
          type="button"
          onClick={onToggle}
          className="absolute top-1/2 right-2.5 flex size-8 -translate-y-1/2 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent text-[var(--op-muted)] hover:text-[var(--op-ink)]"
          aria-label={show ? "Hide password" : "Show password"}
        >
          {show ? <EyeOffIcon className="size-4" /> : <EyeIcon className="size-4" />}
        </button>
      </div>
    </div>
  );
}

// Searchable list: 238 countries is too many for a plain dropdown.
function CountryPicker({ label, selected, onPick, show, hideDial }: {
  label: string;
  selected?: Country;
  onPick: (c: Country) => void;
  show: (c: Country) => React.ReactNode;
  hideDial?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);

  const q = query.trim().toLowerCase().replace(/^\+/, "");
  const matches = q ? COUNTRIES.filter((c) => c.name.toLowerCase().includes(q) || c.dial.startsWith(q) || c.iso.toLowerCase() === q) : COUNTRIES;

  useEffect(() => {
    listRef.current?.children[active]?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  function onOpenChange(next: boolean) {
    setOpen(next);
    setQuery("");
    setActive(Math.max(0, selected ? COUNTRIES.indexOf(selected) : 0));
  }

  function pick(c: Country) {
    onPick(c);
    setOpen(false);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") setActive((i) => Math.min(i + 1, matches.length - 1));
    else if (e.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
    else if (e.key === "Enter" && matches[active]) pick(matches[active]);
    else return;
    e.preventDefault();
  }

  return (
    <div className={`${authLabel} h-full`}>
      <span className="leading-tight">{label}</span>
      <Popover.Root open={open} onOpenChange={onOpenChange}>
        <Popover.Trigger className={`${authInput} mt-auto flex cursor-pointer items-center justify-between gap-2 text-left`} aria-label={label}>
          <span className="truncate">{selected ? show(selected) : <span className="text-[var(--op-muted)]">Select</span>}</span>
          <ChevronDownIcon className="size-4 shrink-0 text-[var(--op-muted)]" />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content
            align="start"
            sideOffset={6}
            className="z-50 w-72 min-w-(--radix-popover-trigger-width) overflow-hidden rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] text-[var(--op-ink)] shadow-[0_12px_32px_rgba(0,0,0,0.35)]"
          >
            <div className="flex items-center gap-2 border-b border-[var(--op-line-3)] px-3">
              <SearchIcon className="size-4 shrink-0 text-[var(--op-muted)]" />
              <input
                autoFocus
                value={query}
                onChange={(e) => { setQuery(e.target.value); setActive(0); }}
                onKeyDown={onKeyDown}
                placeholder="Search country or code"
                className="h-10 w-full bg-transparent text-sm outline-none placeholder:text-[var(--op-muted)]"
              />
            </div>
            <ul ref={listRef} role="listbox" className="m-0 max-h-64 list-none overflow-y-auto p-1">
              {matches.map((c, i) => (
                <li
                  key={c.iso}
                  role="option"
                  aria-selected={c === selected}
                  onMouseMove={() => setActive(i)}
                  onClick={() => pick(c)}
                  className={`flex cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-sm ${i === active ? "bg-[var(--op-line-3)]" : ""}`}
                >
                  <span className="flex-1 truncate">{c.name}</span>
                  {!hideDial && <span className="tabular-nums text-[var(--op-muted)]">+{c.dial}</span>}
                  <CheckIcon className={`size-4 shrink-0 text-[#E8A57E] ${c === selected ? "" : "invisible"}`} />
                </li>
              ))}
              {!matches.length && <li className="px-2.5 py-2 text-sm text-[var(--op-muted)]">No matches</li>}
            </ul>
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
    </div>
  );
}
