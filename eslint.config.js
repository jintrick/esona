import js from "@eslint/js";
import { defineConfig } from "eslint/config";
import resonaPlugin from "./tools/ui-lint/eslint-resona.mjs";

export default defineConfig([
  {
    files: [
      "app/static/js/form.js",
      "app/static/js/styleguide.js",
      "app/static/js/form-messages.js",
      "app/static/js/toast.js",
      "app/static/js/specified-disease.js",
      "tests/js/**/*.js",
      "vitest.config.js",
    ],
    plugins: { js },
    extends: ["js/recommended"],
    languageOptions: { sourceType: "module" },
  },
  {
    files: ["app/static/js/**/*.js"],
    plugins: { resona: resonaPlugin },
    rules: {
      "resona/no-ambiguous-copy-wording": "error",
    },
  },
  {
    files: ["app/static/js/**/*.js", "tests/js/**/*.js"],
    languageOptions: {
      globals: {
        document: "readonly",
        window: "readonly",
        Event: "readonly",
        KeyboardEvent: "readonly",
        IntersectionObserver: "readonly",
        FormMessages: "readonly",
        MutationObserver: "readonly",
        setTimeout: "readonly",
        clearTimeout: "readonly",
        confirm: "readonly",
      },
    },
  },
]);
