# Runs inside the sandbox, under the approved interpreter. Standard library only. It gives the script `inputs` and `outputs`,
# and collects `outputs` and `result` when the script ends.
import json
import os
import runpy
import sys
import traceback


def missing(requirements):
    from importlib import metadata, util
    out = []
    for req in requirements:
        name, _, version = req.partition("==")
        try:
            found = metadata.version(name)
            if version and found != version:
                out.append("%s (installed: %s)" % (req, found))
        except metadata.PackageNotFoundError:
            if version or not util.find_spec(name.replace("-", "_").split(".")[0]):
                out.append(req)
    return out


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        spec = json.load(f)

    def finish(code, **data):
        try:
            text = json.dumps(data, allow_nan=False)
            if len(text) > 262144:
                raise ValueError("outputs and result are larger than 256 KB")
        except (TypeError, ValueError, RecursionError) as exc:
            sys.stderr.write("outputs / result cannot be returned: %s\n" % exc)
            code, text = 1, json.dumps({"error": "OUTPUT_NOT_SERIALIZABLE"})
        with open(spec["result_file"], "w", encoding="utf-8") as f:
            f.write(text)
        sys.stdout.flush()
        sys.stderr.flush()
        sys.exit(code)

    lacking = missing(spec["requirements"])
    if lacking:
        sys.stderr.write("required libraries are not installed for this interpreter: %s\n" % ", ".join(lacking))
        finish(1, error="DEPENDENCY_MISSING")
    script = spec["script"]
    sys.argv = [script] + spec["arguments"]
    sys.path.insert(0, os.path.dirname(script))
    outputs = {}
    try:
        namespace = runpy.run_path(script, init_globals={"inputs": spec["inputs"], "outputs": outputs}, run_name="__main__")
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 1
        if exc.code is not None and not isinstance(exc.code, int):
            sys.stderr.write("%s\n" % exc.code)
        finish(code, outputs=outputs)
    except BaseException as exc:
        frames = exc.__traceback__
        while frames and frames.tb_frame.f_code.co_filename != script:        # hide the wrapper's own frames
            frames = frames.tb_next
        traceback.print_exception(type(exc), exc, frames)
        finish(1, error=type(exc).__name__, outputs=outputs)
    else:
        final = namespace.get("outputs")
        finish(0, outputs=final if isinstance(final, dict) else outputs, result=namespace.get("result"))


if __name__ == "__main__":
    main()
