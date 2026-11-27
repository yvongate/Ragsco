import { describe, expect, it } from "vitest";
import { estUrlHttp } from "@/lib/markdown-assaini";

const inv = (...codes: number[]) => String.fromCharCode(...codes);

describe("estUrlHttp", () => {
  it.each(["http://exemple.fr", "https://exemple.fr/a?b=1#c", "HTTPS://EXEMPLE.FR", "https://exemple.fr:8443/x"])(
    "accepte %s",
    (url) => expect(estUrlHttp(url)).toBe(true),
  );

  it.each([
    "javascript:alert(1)",
    "JaVaScRiPt:alert(1)",
    " javascript:alert(1)",
    "java\tscript:alert(1)",
    "java\nscript:alert(1)",
    "jav&#x09;ascript:alert(1)",
    "&#106;avascript:alert(1)",
    "%6Aavascript:alert(1)",
    "data:text/html;base64,PHNjcmlwdD4=",
    "DATA:text/html,<b>x</b>",
    "vbscript:msgbox(1)",
    "file:///etc/passwd",
    "mailto:a@b.fr",
    "ftp://exemple.fr",
    "/chemin/relatif",
    "//exemple.fr",
    "#ancre",
    "http:exemple.fr",
    "http:///x",
    "https://",
    "http://exa mple.fr",
    " https://exemple.fr",
    "https://exemple.fr\n",
    "",
  ])("refuse %j", (url) => expect(estUrlHttp(url)).toBe(false));

  it("refuse les caractères invisibles et de contrôle", () => {
    expect(estUrlHttp(inv(0x200b) + "https://exemple.fr")).toBe(false);
    expect(estUrlHttp("java" + inv(0x00) + "script:alert(1)")).toBe(false);
    expect(estUrlHttp("https://exemple" + inv(0xad) + ".fr")).toBe(false);
    expect(estUrlHttp(inv(0xfeff) + "javascript:alert(1)")).toBe(false);
    expect(estUrlHttp("https://exemple.fr" + inv(0x2028))).toBe(false);
  });

  it("refuse null et undefined", () => {
    expect(estUrlHttp(null)).toBe(false);
    expect(estUrlHttp(undefined)).toBe(false);
  });
});
