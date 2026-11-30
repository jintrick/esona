import { resolve } from "node:path";

export default {
  plugins: ["./stylelint-resona.mjs"],
  referenceFiles: [resolve("app/static/css/tokens.css")],
  rules: {
    "color-no-hex": true,
    "color-named": "never",
    "function-disallowed-list": ["rgb", "rgba", "hsl", "hsla"],
    "function-url-no-scheme-relative": true,
    "function-url-scheme-disallowed-list": ["http", "https"],
    "no-unknown-custom-properties": true,
    "resona/design-tokens": [true, { tokenFile: "app/static/css/tokens.css" }],
  },
  overrides: [
    {
      files: ["**/tokens.css"],
      rules: {
        "color-no-hex": null,
        "color-named": null,
        "function-disallowed-list": null,
      },
    },
  ],
};
