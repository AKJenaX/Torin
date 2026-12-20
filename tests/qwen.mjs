// Local single-token classification. Only prompts and choice letters cross stdin.
import {createInterface} from "node:readline";
import {readFileSync} from "node:fs";
import {getLlama} from "../lab/.runtime/p2-node/node_modules/node-llama-cpp/dist/index.js";

const llama = await getLlama({gpu: false, build: "never"});
const model = await llama.loadModel({modelPath: process.argv[2], gpuLayers: 0});
const limit = Number(process.argv[3]);
const context = await model.createContext({contextSize: limit, batchSize: 256, threads: 4});
const sequence = context.getSequence();
const send = data => process.stdout.write(JSON.stringify(data) + "\n");
const pkg = new URL("../lab/.runtime/p2-node/node_modules/node-llama-cpp/package.json", import.meta.url);
send({ready: true, runtime: "node-llama-cpp " + JSON.parse(readFileSync(pkg)).version, node: process.version});
for await (const line of createInterface({input: process.stdin})) {
    const {prompt, letters} = JSON.parse(line);
    const tokens = model.tokenize(prompt, true);
    if (tokens.length >= limit) throw Error("Prompt exceeds context budget");
    // Keep only identical leading tokens, never a prior answer or differing suffix.
    const prefix = Math.min(sequence.compareContextTokens(tokens).firstDifferentIndex, tokens.length - 1);
    if (sequence.nextTokenIndex > prefix)
        await sequence.eraseContextTokenRanges([{start: prefix, end: sequence.nextTokenIndex}]);
    const input = tokens.slice(prefix, -1);
    input.push([tokens.at(-1), {generateNext: {
        probabilities: true, options: {temperature: 1, topK: 0, topP: 1, minP: 0, seed: 17}
    }}]);
    const output = await sequence.controlledEvaluate(input);
    const distribution = output.at(-1).next.probabilities;
    const probabilities = {};
    for (const letter of letters) {
        const ids = model.tokenize(letter);
        if (ids.length !== 1 || !distribution.has(ids[0])) throw Error("Missing choice token");
        probabilities[letter] = distribution.get(ids[0]);
    }
    send({probabilities, tokens: tokens.length, prefix});
}
await llama.dispose();
