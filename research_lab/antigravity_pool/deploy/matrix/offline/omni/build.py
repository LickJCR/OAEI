"""Derive a networkless test image from the exact v3.8.56 release, never a live container."""

import argparse
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = "sha256:8ec985a2da33731839d8c19810cc19736aee9907ef3869800e167918c090aded"
CHUNKS = ".build/next/server/chunks/"
LOADER = 'require("/app/oaei.cjs")'


def transform(name, data):
    def change(old, new):
        nonlocal data
        if data.count(old) != 1:
            raise ValueError(f"ambiguous source location in {name}: {old}")
        data = data.replace(old, new)

    if name in ("2898", "35329", "74930"):
        # open-sse/services/roleNormalizer.ts. Keep per-model overrides.
        change(
            '!!e.has(c)||!c.startsWith("openai-compatible-")&&!!c.includes("openai")',
            '!!e.has(c)||c.startsWith("openai-compatible-")||c.includes("openai")',
        )
    if name in ("3780", "87404"):
        # open-sse/utils/streamHandler.ts, only the synthetic Chat error frame.
        change("return w(h,{includeDone:!0})", "return w(h,{includeDone:!1})")
    if name in ("3780", "45141"):
        # src/sse/handlers/chat.ts. Y = custom OpenAI-compatible, f = combo,
        # ac = forced combo test, cm = additional keys, af = selected auth.
        direct = f"Y&&!f&&!ac&&{LOADER}.directKey(af)"
        change(
            "skipUpstreamRetry:r.skipUpstreamRetry??!1,accountFailoverAvailable:bv,nonReplayableRequest:Y",
            f"skipUpstreamRetry:({direct})||(r.skipUpstreamRetry??!1),accountFailoverAvailable:bv,nonReplayableRequest:Y",
        )
        retry = "if(!bG.matches(bw.response)&&!r.emergencyFallbackTried"
        change(retry, f"if(!(503===bw.status&&{direct})&&" + retry[3:])
        mark = "cn=401===bw.status,co=ch||(0,X.RU)(bw,cn,cm,W)"
        change(mark, mark + f"||(Y&&!f&&!ac&&!cm&&{LOADER}.requestScoped(b9,af,bw,bV))")
        # Keep upstream wait hints in the native cooldown calculation. The
        # translated response may already have dropped Retry-After.
        change(
            "headers:bw.response.headers,quotaScopeHeaders:bV",
            f"headers:bw.response.headers,quotaScopeHeaders:bV,oaeiDirect:503===bw.status&&{direct}",
        )
        done = "let b9=N?.connectionId||af.connectionId;if(bw.success){"
        change(done, done + f"if(Y){LOADER}.recovered(b9);")
    if name in ("23977", "59985"):
        # src/sse/services/auth.ts. Both model and connection policies start
        # with the fallback result. Preserve the longer native delay.
        # The local endpoint preset disables all wait hints even when the
        # administrator opted in. Only honor explicit, valid 503 wait hints.
        local = "z=y&&(0,ax.RU)(p?.providerSpecificData?.baseUrl)"
        change(local, local + f"&&!(j.oaeiDirect&&{LOADER}.hint(j.quotaScopeHeaders,y)>0)")
        end = "upstreamBody:j.upstreamErrorBody},null,await bI(f));"
        change(end, end + f"if(j.oaeiDirect)B={LOADER}.backoff(B,j.quotaScopeHeaders,z);")
    return data


def sha(data):
    return hashlib.sha256(data).hexdigest()


def recipe():
    return sha(
        b"\0".join((HERE / name).read_bytes() for name in ("build.py", "chunks.json", "policy.cjs"))
    )


def docker(*args, payload=None):
    return subprocess.check_output(["docker", *args], input=payload, timeout=120)


def derive():
    cid = docker("create", "--network", "none", "--pull", "never", PARENT).decode().strip()
    try:
        files = {
            "oaei.cjs": (HERE / "policy.cjs").read_bytes(),
            "oaei-LICENSE": (HERE / "LICENSE").read_bytes(),
        }
        for name, expected in json.loads((HERE / "chunks.json").read_text()).items():
            path = CHUNKS + name + ".js"
            blob = docker("cp", f"{cid}:/app/{path}", "-")
            with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
                raw = archive.extractfile(archive.getmembers()[0]).read()
            if sha(raw) != expected:
                raise ValueError("unexpected input " + path)
            patched = transform(name, raw.decode()).encode()
            if patched == raw:
                raise ValueError("unchanged " + path)
            files[path] = patched
        buf = io.BytesIO()
        with tarfile.open(mode="w", fileobj=buf) as tar:
            for name, data in files.items():
                if name.endswith((".js", ".cjs")):
                    docker(
                        "run",
                        "--rm",
                        "--network",
                        "none",
                        "--pull",
                        "never",
                        "--cap-drop",
                        "ALL",
                        "--entrypoint",
                        "node",
                        "-i",
                        PARENT,
                        "--check",
                        payload=data,
                    )
                info = tarfile.TarInfo(name)
                info.mode = 0o644
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        docker("cp", "-", f"{cid}:/app/", payload=buf.getvalue())
        fingerprint = recipe()
        image = (
            docker(
                "commit",
                "--change",
                f"LABEL io.oaei.recipe={fingerprint}",
                cid,
                "oaei/omniroute:3.8.56-" + fingerprint[:12],
            )
            .decode()
            .strip()
        )
        return {
            "parent": PARENT,
            "image": image,
            "recipe": fingerprint,
            "changes": {name: sha(data) for name, data in files.items()},
        }
    finally:
        docker("rm", "-v", cid)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    opts = cli.parse_args()
    if opts.output.exists():
        raise FileExistsError(opts.output)
    manifest = derive()
    opts.output.write_text(json.dumps(manifest, indent=2) + "\n")
    print(manifest["image"])
