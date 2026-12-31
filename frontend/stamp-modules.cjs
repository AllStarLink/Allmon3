const { createHash } = require("node:crypto");
const { readdirSync, readFileSync, realpathSync, writeFileSync } = require("node:fs");
const { createRequire } = require("node:module");
const { join } = require("node:path");

const [, , compiler, outputDirectory] = process.argv;
const ts = createRequire(realpathSync(compiler))("..");

function listModules(directory) {
    return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
        const path = join(directory, entry.name);
        if (entry.isDirectory()) {
            return listModules(path);
        }
        return entry.name.endsWith(".js") ? [path] : [];
    });
}

const files = listModules(outputDirectory).sort();
const modules = files.map((path) => [path, readFileSync(path, "utf8")]);
const version = createHash("sha256").update(JSON.stringify(modules)).digest("hex");

for (const [path, source] of modules) {
    const tree = ts.createSourceFile(path, source, ts.ScriptTarget.ES2022, true, ts.ScriptKind.JS);
    const insertions = [];

    function visit(node) {
        const specifier = ts.isImportDeclaration(node) || ts.isExportDeclaration(node)
            ? node.moduleSpecifier
            : ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword
                ? node.arguments[0]
                : undefined;
        if (specifier && ts.isStringLiteral(specifier) && /^\.\.?\/.+\.js$/.test(specifier.text)) {
            insertions.push(specifier.getEnd() - 1);
        }
        ts.forEachChild(node, visit);
    }

    visit(tree);
    let stamped = source;
    for (const position of insertions.reverse()) {
        stamped = stamped.slice(0, position) + `?build=${version}` + stamped.slice(position);
    }
    writeFileSync(path, stamped);
}

writeFileSync(join(outputDirectory, ".build-id"), version + "\n");
