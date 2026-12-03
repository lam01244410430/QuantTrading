"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { Lock } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { LanguageSwitcher } from "@/components/language-switcher";
import { useI18n } from "@/components/locale-provider";
import { tError } from "@/lib/i18n/translate";

export function LoginForm() {
  const router = useRouter();
  const { t } = useI18n();
  const [username, setUsername] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [submitting, setSubmitting] = React.useState(false);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);

    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });

      const payload = (await response.json().catch(() => ({}))) as {
        ok?: boolean;
        error?: string;
      };

      if (!response.ok || !payload.ok) {
        const retryAfter = response.headers.get("retry-after");
        if (response.status === 429 && retryAfter) {
          setError(t("login.tooMany", { seconds: retryAfter }));
        } else {
          setError(payload.error ? tError(t, payload.error) : t("login.failed"));
        }
        return;
      }

      setPassword("");
      router.refresh();
    } catch {
      setError(t("login.unreachable"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-between px-4 py-10">
      <div className="flex justify-end text-text-muted"><LanguageSwitcher /></div>
      <div className="my-auto">
        <div className="mb-5 flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded bg-accent text-accent-fg">
            <Lock className="h-4 w-4" aria-hidden="true" />
          </div>
          <div>
            <h1 className="font-sans text-xl font-semibold leading-tight text-text">
              {t("login.title")}
            </h1>
            <p className="text-meta text-text-muted">
              {t("login.subtitle")}
            </p>
          </div>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>{t("login.signIn")}</CardTitle>
            <CardDescription>
              {t("login.description")}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form method="post" onSubmit={handleSubmit} className="space-y-4" noValidate>
              <div className="space-y-1.5">
                <label htmlFor="username" className="block text-meta font-semibold text-text">
                  {t("login.username")}
                </label>
                <Input
                  id="username"
                  name="username"
                  type="text"
                  autoComplete="username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                  disabled={submitting}
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="password" className="block text-meta font-semibold text-text">
                  {t("login.password")}
                </label>
                <Input
                  id="password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  disabled={submitting}
                />
              </div>

              {error ? (
                <div
                  role="alert"
                  className="rounded border border-negative bg-negative-bg px-3 py-2 text-meta text-negative"
                >
                  {error}
                </div>
              ) : null}

              <Button type="submit" className="w-full" disabled={submitting}>
                {submitting ? t("login.signingIn") : t("login.signIn")}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>

      <footer className="mt-8 border-t border-border pt-4 text-center text-meta text-text-muted">
        <p>
          {t("login.footer")}
        </p>
        <p className="mt-1">
          {t("login.chartsBy")}{" "}
          <a
            href="https://www.tradingview.com/"
            target="_blank"
            rel="noopener noreferrer"
            className="text-accent hover:underline"
          >
            TradingView Lightweight Charts
          </a>{" "}
          (Apache 2.0).
        </p>
      </footer>
    </main>
  );
}
