# 预览音画复核的实验脚本

仅用于核查算法、阈值和统计口径。使用真实视频的运行只在本地完成。`<SYSTEM_FRAMEWORKS>` 指 macOS 系统框架目录。仓库没有这些输入，不要在证据目录中执行会写同名结果的代码。参见[测量结果及边界](verification.md)。

## 样本对齐、相关窗口和试音增益

### audio-py

原文件 `evidence/av/audio.py`

```python
"""macOS arm64. Only the local renderings and shot are decoded, to memory."""

from pathlib import Path
from array import array
from math import sin, cos, pi, log10, sqrt
import subprocess as sp, ctypes as ct, csv, json

root = Path(__file__).resolve().parents[2] / "resolve"
dot = ct.CDLL("<SYSTEM_FRAMEWORKS>/Accelerate.framework/Accelerate").vDSP_dotpr
dot.argtypes = (ct.c_void_p, ct.c_long, ct.c_void_p, ct.c_long, ct.POINTER(ct.c_float), ct.c_ulong)
dot.restype = None


def db(x):
    return round(20 * log10(max(abs(x), 1e-12)), 5)


def decode(name):
    return array(
        "f",
        sp.check_output(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-i",
                str(root / name),
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "2",
                "-ar",
                "48000",
                "-f",
                "f32le",
                "-",
            ]
        ),
    )


def dotpr(t, u, n, j=0):
    z = ct.c_float()
    dot(t.buffer_info()[0], 1, u.buffer_info()[0] + 4 * j, 1, ct.byref(z), n)
    return z.value


files = ["20261216.mov", "calibration.wav", "V2_A.mp4", "V2_B.mp4"]
probes = []
for p in files:
    probe = json.loads(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,index,codec_name,start_pts,time_base,start_time,duration_ts,duration,sample_rate,channels,width,height,r_frame_rate,nb_frames",
                "-of",
                "json",
                str(root / p),
            ]
        )
    )
    probes.append([p, *probe["streams"]])
Path("probes.json").write_text(json.dumps(probes, indent=1))
x0, tone, aa, bb = map(decode, files)
print("48k stereo decoded sample counts", *[len(t) // 2 for t in [x0, tone, aa, bb]])
pts = int(next(q["start_pts"] for q in probes[0][1:] if q["codec_type"] == "audio"))
assert pts == 321
n = 324 * 1600
w = 2 * pi * 997 / 48000


# Pair the sample at video PTS j/48k with decoded track index j-321.
def source(c):
    src = x0[c::2]
    return (
        array("f", [0] * pts)
        + src[: 1600 - pts]
        + src[88 * 1600 - pts : 100 * 1600 - pts]
        + src[284 * 1600 - pts : 595 * 1600 - pts]
    )


def quadrature(a):
    freq = []
    for fn in (cos, sin):
        col = array("f", (fn(w * i) for i in range(len(a))))
        freq.append(dotpr(a, col, len(a)) * 2 / len(a))
    return freq


def energy(a):
    return db(sqrt(dotpr(a, a, len(a)) / len(a)))


def remove997(a):
    c, s = quadrature(a)
    return array("f", (y - c * cos(w * i) - s * sin(w * i) for i, y in enumerate(a)))


def corr(x, y, start, end):
    a = remove997(x[start:end])
    N = len(a)
    low = max(-7200, -start)
    high = min(7200, len(y) - end)
    b = remove997(y[start + low : end + high])
    power = dotpr(b, b, N)
    pwrx = dotpr(a, a, N)
    r = []
    for i in range(high - low + 1):
        if i:
            power += b[i + N - 1] ** 2 - b[i - 1] ** 2
        r.append(dotpr(a, b, N, i) / sqrt(max(1e-12, pwrx * power)))
    k = r.index(max(r))
    return k + low, round(r[k], 5), energy(a)


with open("correlations.csv", "w") as f:
    out = csv.writer(f)
    out.writerow(
        [
            "version",
            "channel",
            "first_frame",
            "end_exclusive",
            "peak_lag_samples",
            "ms_positive_late",
            "r",
            "src_dBFS_rms_removed997",
        ]
    )
    for c in (0, 1):
        x = source(c)
        print("channel", c, "input tone peak", db(max(map(abs, tone[c::2]))))
        for label, mix in [("A", aa), ("B", bb)]:
            y = mix[c::2]
            print(
                label,
                "peak",
                db(max(map(abs, y))),
                "RMS",
                energy(y[:n]),
                "tail RMS",
                energy(y[n:]),
                "last 1280 RMS",
                energy(y[-1280:]),
            )
            # 0.25..10.25 seconds, exactly 9970 sinusoidal cycles, excludes fade and end padding.
            sub = slice(12000, 492000)
            l, r = quadrature(y[sub])
            u, v = quadrature(x[sub])
            print(
                label,
                "tone dBFS over 10s",
                db(sqrt(l * l + r * r)),
                "src",
                db(sqrt(u * u + v * v)),
                "phase",
                round(l, 6),
                round(r, 6),
            )
            for start, end in [
                (0, 1),
                (2, 12),
                (14, 29),
                (30, 45),
                (60, 75),
                (100, 115),
                (125, 140),
                (160, 175),
                (200, 215),
                (255, 270),
                (300, 315),
                (315, 324),
            ]:
                lag, r, rms = corr(x, y, start * 1600, end * 1600)
                out.writerow([label, c, start, end, lag, round(lag / 48, 5), r, rms])
        d = array("f", (a - b for a, b in zip(aa[c::2][sub], bb[c::2][sub])))
        u, v = quadrature(d)
        print("A-B tone dBFS", db(sqrt(u * u + v * v)), "residual RMS", energy(remove997(d)))
```

## 字幕时序与像素区域

### captions-py

原文件 `evidence/av/captions.py`

```python
"""Build scene-specific white-glyph templates from the rendered file itself."""

from pathlib import Path
import subprocess as sp
import csv, re
from fractions import Fraction as F

d = Path(__file__).resolve().parent
inp = d.parents[1] / "resolve"


def spans(seq):
    out = []
    for i, v in enumerate(seq):
        if v:
            if not out or out[-1][1] != i:
                out.append([i, i + 1])
            else:
                out[-1][1] += 1
    return out


def time(s):
    h, m, s = re.split(":", s)
    return round((int(h) * 3600 + int(m) * 60 + F(s.replace(",", "."))) * 30)


expected = [
    (time(a), time(b))
    for a, b in re.findall(r"([\d:,]+) --> ([\d:,]+)", (inp / "reference.srt").read_text())
]
for tag in "AB":
    n = 324 * 101
    raw = sp.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(inp / f"V2_{tag}.mp4"),
            "-vf",
            "scale=540:960:flags=area,format=rgb24,crop=324:101:108:679",
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert len(raw) == 324 * n * 3
    masks = []
    for j in range(324):
        a = raw[n * 3 * j : n * 3 * (j + 1)]
        masks.append(
            {
                i // 3
                for i in range(0, len(a), 3)
                if a[i] > 215 and a[i + 1] > 210 and a[i + 2] > 200
            }
        )
    cols = []
    for i, (t, (a, b)) in enumerate(zip([24, 132, 180, 222, 255], expected)):
        ref = masks[t]
        scores = [len(m & ref) / len(ref) for m in masks]
        inside = min(scores[a:b])
        outside = max(scores[:a] + scores[b:])
        print(
            tag,
            "cue",
            i + 1,
            "reference",
            t,
            "min inside",
            round(inside, 3),
            "max outside",
            round(outside, 3),
            "observed",
            spans(v >= 0.65 for v in scores),
            "expected",
            a,
            b,
        )
        cols.append([round(v, 4) for v in scores])
    with (d / f"{tag}-mask.csv").open("w") as f:
        w = csv.writer(f)
        w.writerow(["frame", "cue1", "cue2", "cue3", "cue4", "cue5"])
        w.writerows(zip(range(324), *cols))
```

### video-py

原文件 `evidence/av/video.py`

```python
"""Run locally in this folder. No third party Python packages."""

import subprocess as sp
import tempfile
from pathlib import Path
from statistics import mean
import csv

d = Path(__file__).resolve().parent
inp = d.parents[1] / "resolve"


def montage(tag, output, frames, cols, region):
    select = "+".join("eq(n,%d)" % i for i in frames)
    vf = f"select='{select}',{region},tile={cols}x{len(frames) // cols}:padding=3:color=gray"
    sp.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(inp / f"V2_{tag}.mp4"),
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-q:v",
            "2",
            "-y",
            str(d / output),
        ],
        check=True,
    )
    print(output, frames)


def ranges(values):
    out = []
    for i, v in enumerate(values):
        if v:
            if not out or out[-1][1] != i:
                out.append([i, i + 1])
            else:
                out[-1][1] += 1
    return out


with tempfile.TemporaryDirectory(dir=d) as tmp:
    program = Path(tmp) / "regions"
    sp.run(["clang", "-O3", str(d / "regions.c"), "-o", str(program)], check=True)
    stats = {}
    for tag in "AB":
        path = d / f"{tag}-frames.csv"
        with (
            sp.Popen(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-i",
                    str(inp / f"V2_{tag}.mp4"),
                    "-map",
                    "0:v:0",
                    "-vf",
                    "scale=540:960:flags=area",
                    "-pix_fmt",
                    "rgb24",
                    "-fps_mode",
                    "passthrough",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                stdout=sp.PIPE,
            ) as p,
            path.open("wb") as dest,
        ):
            sp.run([str(program)], stdin=p.stdout, stdout=dest, check=True)
            assert p.wait() == 0
        with path.open() as f:
            s = stats[tag] = [list(map(float, x)) for x in list(csv.reader(f))[1:]]
        assert len(s) == 324
        print(
            tag,
            "bright area only, see captions.log for timing",
            ranges(row[1] > 36 for row in s),
            "card",
            ranges(row[5] > 500 for row in s),
        )
        print(
            tag, "lead", [(n, int(s[n][2])) for n in (17, 18, 24, 25, 30, 38, 47, 59, 65, 70, 78)]
        )
        print(
            tag,
            "amount",
            [
                (n, int(s[n][3]), int(s[n][4]))
                for n in (78, 79, 82, 83, 84, 87, 88, 92, 93, 100, 114, 115)
            ],
        )
        print(
            tag,
            "card",
            [
                (n, int(s[n][5]), s[n][7])
                for n in (
                    121,
                    122,
                    123,
                    124,
                    125,
                    126,
                    127,
                    128,
                    129,
                    132,
                    139,
                    202,
                    203,
                    205,
                    208,
                    210,
                    212,
                    213,
                    214,
                    215,
                    216,
                    271,
                    272,
                )
            ],
        )
        montage(
            tag,
            tag + "-amount.jpg",
            [78, 79, 82, 83, 84, 87, 88, 92, 93, 100, 114, 115],
            3,
            "crop=860:270:110:1310,scale=430:135",
        )
    for i, j in [(0, 13), (13, 324)]:
        print(
            "B-A mid RGB",
            i,
            j,
            [
                round(mean(stats["B"][f][c] - stats["A"][f][c] for f in range(i, j)), 4)
                for c in [8, 9, 10]
            ],
        )
montage(
    "A",
    "A-cues.jpg",
    [
        17,
        18,
        25,
        30,
        38,
        47,
        59,
        65,
        70,
        114,
        115,
        119,
        120,
        147,
        148,
        157,
        158,
        208,
        209,
        242,
        243,
        249,
        250,
        323,
    ],
    4,
    "crop=860:270:110:1310,scale=430:135",
)
montage(
    "A",
    "A-card.jpg",
    [121, 122, 124, 126, 128, 130, 132, 139, 202, 205, 207, 209, 211, 213, 215, 271],
    4,
    "crop=920:254:80:128,scale=460:127",
)
for tag in "AB":
    montage(
        tag,
        tag + "-full.jpg",
        [17, 18, 70, 79, 90, 100, 120, 130, 172, 209, 250, 323],
        6,
        "scale=270:480",
    )
```

### regions-c

原文件 `evidence/av/regions.c`

```c
#include <stdio.h>
#include <stdlib.h>
int main(void){
    static unsigned char frame[960][540][3];
    printf("frame,subtitle_white,lead_white,amount_gold,amount_mint,card_below160,card_below100,card_mean,midR,midG,midB\n");
    int n=0;
    while (fread(frame,1,sizeof(frame),stdin)==sizeof(frame)){
        long white=0,top=0,gold=0,mint=0,card=0,card2=0;
        double csum=0,s[3]={0,0,0};
        for(int y=0;y<960;y++) for(int x=0;x<540;x++){
            unsigned char *p=frame[y][x];
            int r=p[0],g=p[1],b=p[2];
            if(y>=679 && y<780 && x>=108 && x<432){
                if(r>215 && g>210 && b>200){
                    white++;
                    if(y<722) top++;
                }
                if(y>=723 && x<277){
                    if(r>190 && g>125 && b<133 && r-b>90) gold++;
                    if(r<142 && g>180 && b>159 && g-r>65) mint++;
                }
            }
            if(y>=62 && y<195 && x>=50 && x<490){
                card+=g<160; card2+=g<100; csum+=g;
            }
            if(y>=210 && y<632 && x>=35 && x<505){
                for(int k=0;k<3;k++)s[k]+=p[k];
            }
        }
        printf("%d,%ld,%ld,%ld,%ld,%ld,%ld,%.3f,%.3f,%.3f,%.3f\n",n++,white,top,gold,mint,card,card2,csum/(133*440),s[0]/(422*470),s[1]/(422*470),s[2]/(422*470));
    }
    return n==324 ? 0 : 1;
}
```

## 相邻源帧与缩放搜索

### match-py

原文件 `evidence/av/match.py`

```python
from pathlib import Path
import subprocess as sp, tempfile

d = Path(__file__).resolve().parent
inp = d.parents[1] / "resolve"


def decode(p, n):
    stream = sp.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(inp / p),
            "-map",
            "0:v:0",
            "-frames:v",
            str(n),
            "-vf",
            "scale=216:384:flags=area",
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert len(stream) == 216 * 384 * n
    return stream


with tempfile.TemporaryDirectory(dir=d) as tmp:
    program = Path(tmp) / "match"
    sp.run(["clang", "-O3", str(d / "match.c"), "-o", str(program)], check=True)
    original = decode("20261216.mov", 597)
    for tag in "AB":
        with (d / f"{tag}-matching.csv").open("wb") as f:
            sp.run(
                [str(program)], input=original + decode(f"V2_{tag}.mp4", 324), stdout=f, check=True
            )
```

### match-c

原文件 `evidence/av/match.c`

```c
#include <math.h>
#include <stdio.h>
#define F (216*384)
static unsigned char source[597][F], render[324][F];
static double score(int n,int src,double scale,double dx,double dy){
    double sx=0,sy=0,sxx=0,syy=0,sxy=0;
    int count=0;
    for(int y=90;y<240;y+=2)for(int x=60;x<156;x+=2){
        double xx=(x-107.5)/scale+107.5+dx, yy=(y-191.5)/scale+191.5+dy;
        int i=(int)xx,j=(int)yy;
        double u=xx-i,v=yy-j;
        unsigned char *q=source[src]+j*216+i;
        double a=(1-u)*((1-v)*q[0]+v*q[216])+u*((1-v)*q[1]+v*q[217]);
        double b=render[n][y*216+x];
        sx+=a;sy+=b;sxx+=a*a;syy+=b*b;sxy+=a*b;count++;
    }
    return (count*sxy-sx*sy)/sqrt((count*sxx-sx*sx)*(count*syy-sy*sy));
}
static double fit(int n, int target, double *result){
    double best=-2,dx=0,dy=0;
    const double scales[]={1.00,1.03,1.045,1.066,1.09};
    for (int k=0; k<5;k++){
        double scale=scales[k];
        int columns[216], rows[384];
        for (int x=60; x<156; x+=2) columns[x]=round((x-108)/scale+108);
        for (int y=90; y<240; y+=2) rows[y]=round((y-192)/scale+192);
        for(int i=-3;i<=3;i++)for(int j=-3;j<=3;j++){
            int count=0;
            long sx=0,sy=0,sxx=0,syy=0,sxy=0;
            for(int y=90;y<240;y+=2)for(int x=60;x<156;x+=2){
                int a=source[target][(rows[y]+j)*216+columns[x]+i];
                int b=render[n][y*216+x];
                sx+=a; sy+=b; sxx+=a*a; syy+=b*b; sxy+=a*b; count++;
            }
            double v=(double)(count*sxy-sx*sy)/sqrt((double)(count*sxx-sx*sx)*(count*syy-sy*sy));
            if(v>best){best=v; *result=scale;dx=i;dy=j;}
        }
    }
    best=-2;
    double scale=*result;
    for(double h=1;h>0.05;h/=2){
        double x=dx,y=dy,k=scale;
        for(int i=-1;i<=1;i++)for(int j=-1;j<=1;j++)for(int z=-1;z<=1;z++){
            double v=score(n,target,k+z*h*0.012,x+h*i,y+h*j);
            if(v>best){best=v;dx=x+h*i;dy=y+h*j;scale=k+z*h*0.012;}
        }
    }
    *result=scale;
    return best;
}
int main(void){
    if(fread(source,1,sizeof(source),stdin)!=sizeof(source))return 1;
    if(fread(render,1,sizeof(render),stdin)!=sizeof(render))return 2;
    puts("frame,source_index,best_match,offset,r_predicted,r_best,scale");
    for(int fr=0;fr<324;fr++){
        int idx=fr==0?0:fr<13?fr+87:fr+271;
        int opt=-1;
        double best=-2, p=-2, sz=-2;
        for(int c=idx-2;c<=idx+2;c++){
            if(c<0)continue;
            double scal=0;
            double v=fit(fr,c,&scal);
            if(v>best){best=v;opt=c;sz=scal;}
            if(c==idx)p=v;
        }
        printf("%d,%d,%d,%d,%.6f,%.6f,%.3f\n",fr,idx,opt,opt-idx,p,best,sz);
    }
    return 0;
}
```
