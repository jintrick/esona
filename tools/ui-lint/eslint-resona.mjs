import { findAmbiguousCopyWording } from "./copy-wording.mjs";

const noAmbiguousCopyWording = {
  meta: {
    type: "problem",
    docs: {
      description: "Require clipboard wording when mentioning copy in UI strings.",
    },
    schema: [],
  },
  create(context) {
    function checkText(node, text) {
      for (const segment of findAmbiguousCopyWording(text)) {
        context.report({
          node,
          message: `Clarify whether "${segment}" copies to the clipboard ("クリップボードにコピー") or copies form values ("写す").`,
        });
      }
    }

    return {
      Literal(node) {
        if (typeof node.value === "string") {
          checkText(node, node.value);
        }
      },
      TemplateLiteral(node) {
        const combined = node.quasis
          .map((quasi) => quasi.value.cooked ?? quasi.value.raw)
          .join("${}");
        checkText(node, combined);
      },
    };
  },
};

export default {
  rules: {
    "no-ambiguous-copy-wording": noAmbiguousCopyWording,
  },
};
