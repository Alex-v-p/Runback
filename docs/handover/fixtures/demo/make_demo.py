#!/usr/bin/env python3
"""Generate original synthetic fixtures. Python 3.9+, FFmpeg and ffprobe. No pip."""
import argparse
import array
import json
import math
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import wave

HERE = Path(__file__).resolve().parent
LAB = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))
W,H,FPS,SR = 480,270,15,16000
FF = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
CODEC = ["-c:v","libx264","-preset","veryfast","-threads","1","-pix_fmt","yuv420p",
         "-g",str(FPS),"-sc_threshold","0","-c:a","aac","-b:a","48k","-movflags","+faststart"]

# 3x5 glyphs, each row a 3-bit mask. No fonts or external artwork required.
FONT = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-:.",
    "25755 65656 34443 65556 74647 74644 34553 55755 72227 11152 55655 44447 57755 57555 25552 65644 25573 65655 34216 72222 55557 55552 55775 55255 55222 71247 75557 26227 71247 71217 55711 74617 74757 71111 75757 75717 00700 02020 00002".split()))
def rect(buf,x,y,w,h,color):
    x,y,w,h = int(x),int(y),int(w),int(h)
    x1,x2=max(0,x),min(W,x+w)
    if x1>=x2: return
    line=bytes.fromhex(color)*(x2-x1)
    for row in range(max(y,0),min(y+h,H)):
        start=(row*W+x1)*3
        buf[start:start+len(line)]=line

def text(buf,x,y,msg,color,size=2):
    for c in msg:
        for i,bits in enumerate(FONT.get(c,"")):
            for j in range(3):
                if int(bits)&(4>>j): rect(buf,x+j*size,y+i*size,size,size,color)
        x+=4*size

def backdrop():
    b=bytearray(W*H*3)
    rect(b,0,0,W,H,"111C33")
    for band,col in enumerate(("1A2E50","223A5D","2B496A","375679","486781","517481")):
        rect(b,0,39+band*26,W,26,col)
    for i in range(58):
        rect(b,(i*139)%480,40+((i*73)%92),2,2,"8DADC1")
    for y,width in enumerate((16,24,32,36,36,36,32,24,16)):
        rect(b,397-width//2,58+4*y,width,4,"FDD99B")
    for x in range(0,W,4):
        h=34+int(21*math.cos(x/29)+13*math.sin(x/17))
        rect(b,x,206-h,4,h,"253A54")
        h=20+int(14*math.cos(x/20))
        rect(b,x,206-h,4,h,"1C2C41")
    rect(b,0,206,W,4,"5FCEAF")
    rect(b,0,210,W,6,"317B73")
    rect(b,0,216,W,16,"1F454A")
    for x in range(4,W,12):
        rect(b,x,218+(x%5),5,3,"30545D")
    text(b,16,14,"SIGNAL RIDGE","86EFD4")
    text(b,152,14,"SYNTHETIC","7F9DB4")
    return b

SKY=backdrop()
def render(n,t,event):
    b=SKY.copy()
    tag=event["badge"] if event else ""
    if n>1 or t>=2: rect(b,70,200,170,6,"A7A7A3")
    if n>1 or t>=9:
        rect(b,100,159,80,41,"9C5C48")
        for y in range(160,198,8): rect(b,100,y,80,5,"BC7451")
        for j in range(8): rect(b,90+5*j,156-4*j,100-10*j,4,"F09558" if j%2 else "D57241")
        rect(b,139,174,17,26,"372B35")
        rect(b,110,172,18,14,"FFE98C" if n>1 or t>=24 else "24314B")
        rect(b,118,172,2,14,"80444A")
    if n>2 or (n==2 and t>=2):
        for x in (191,220): rect(b,x,105,6,95,"89624C")
        for y in range(121,200,11): rect(b,197,y,23,3,"C1895B")
        rect(b,184,100,49,20,"B86849")
        rect(b,179,93,59,7,"6FDBD4")
        rect(b,190,103,10,9,"FFE98C" if n==4 and t>=1 else "223E59")
    if n>3 or (n==3 and t>=2):
        rect(b,71,180,4,20,"B1C1CB")
        rect(b,48,162,50,21,"91DCF5")
        for j in range(4):
            for k in range(2): rect(b,50+j*12,164+k*9,10,7,"3874BF")
    if n>3 or (n==3 and t>=23):
        rect(b,204,39,9,54,"61EFF2")
        rect(b,207,39,3,54,"CCFFFB")
    if tag in ("DRONE","BOUNCE"):
        x=350+int(20*math.sin(3*t))
        rect(b,x,178,23,18,"C07DEC")
        rect(b,x+6,182,12,6,"372D55")
    if tag=="RED WARDEN":
        x,y=318+int(38*math.sin(t)),112+int(12*math.sin(4*t))
        rect(b,x-18,y+12,116,17,"BE3B55")
        rect(b,x,y,80,42,"E44B54")
        rect(b,x+20,y+10,40,22,"482843")
        rect(b,x+30,y+14,20,12,"FFD676")
    if tag=="VICTORY":
        for i in range(22):
            r=16+((t-16)*55+9*i)%84
            rect(b,352+r*math.cos(i*2.7),131+r*math.sin(i*2.7),5,5,"FFE78B")
    if tag!="DOWN":
        x=336+int(52*math.sin(t*1.6))
        y=177-(int(63*abs(math.sin((t-21)*2*math.pi/7))) if tag=="BOUNCE" else 0)
        rect(b,x,y,18,13,"FFDC69")
        rect(b,x+11,y+3,8,6,"4E4145")
        rect(b,x+2,y+14,14,9,"FA9C42")
        rect(b,x+2,y+23,4,6,"FFF0B4")
        rect(b,x+12,y+23,4,6,"FFF0B4")
    elif t<16.75: rect(b,330,200,28,6,"FFDC69")
    text(b,391,14,f'RUN 0{n}',"F2F1EE")
    text(b,16,245,f'00:{int(t):02d}',"F2F1EE")
    text(b,84,245,tag or "TRAVERSE","FCD384" if tag else "8BABC1")
    rect(b,245,249,215,3,"35485D")
    rect(b,245,249,215*t/LAB["sessions"][n-1]["seconds"],3,"83EAD4")
    return b

def tone(path,s):
    # Synthetic mono cues indicate labelled events, leaving silence between them.
    audio=array.array("h",[0])*(s["seconds"]*SR)
    for ev in s["events"]:
        for i in range(SR//3):
            amp=4400*min(1,i/300,(SR//3-i)/300)
            audio[ev["start"]*SR+i]=int(amp*math.sin(2*math.pi*s["tone_hz"]*i/SR))
    with wave.open(str(path),"wb") as w:
        w.setparams((1,2,SR,0,"NONE","not compressed"))
        w.writeframes(audio.tobytes())

def encode(path,s,n):
    with tempfile.TemporaryDirectory() as folder:
        wav=Path(folder)/"cue.wav"
        tone(wav,s)
        cmd=FF+["-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}","-r",str(FPS),"-i","pipe:0","-i",str(wav)]+CODEC+["-crf","20",str(path)]
        with sp.Popen(cmd,stdin=sp.PIPE) as proc:
            for k in range(s["seconds"]*FPS):
                t=k/FPS
                ev=next((x for x in s["events"] if x["start"]<=t<x["end"]),None)
                proc.stdin.write(render(n,t,ev))
            proc.stdin.close()
            if proc.wait()!=0:
                raise RuntimeError(f"Encoding failed for {path.name}")

def require(ok,why):
    if not ok: raise ValueError(why)

def verify(path,s,bad,copy=False):
    probe=sp.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(path)])
    info=json.loads(probe)
    require(abs(float(info["format"]["duration"])-s["seconds"])<0.15,"Incorrect declared duration")
    require({x["codec_name"] for x in info["streams"]}=={"h264","aac"},"Expected H.264 and AAC")
    v=next(x for x in info["streams"] if x["codec_type"]=="video")
    require(v["width"]==(320 if copy else W),"Wrong video size")
    decode=FF+["-xerror","-threads","1","-i",str(path),"-map","0:v","-map","0:a"]
    # Decode the prefix separately so the negative fixture cannot pass just by being entirely unreadable.
    if bad:
        sp.run(decode+["-t","5","-f","null","-"],check=True)
    full=sp.run(decode+["-f","null","-"],capture_output=True)
    if bad:
        require(full.returncode!=0 and full.stderr, "Damaged fixture unexpectedly decoded")
    else:
        require(full.returncode==0 and not full.stderr,full.stderr.decode(errors="replace"))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True,help="new output directory")
    args=parser.parse_args()
    require(all(shutil.which(x) for x in ("ffmpeg","ffprobe")),"Install FFmpeg and ffprobe with libx264 and AAC encoding")
    out=args.out
    out.mkdir(exist_ok=False,parents=True)
    (out/"source").mkdir()
    (out/"derived").mkdir()
    manifest={"fixture":"signal-ridge-v1","playthrough_id":LAB["playthrough_id"],"sessions":[]}
    total=0
    for n,s in enumerate(LAB["sessions"],1):
        for ev in s["events"]: require(0<=ev["start"]<ev["end"]<=s["seconds"],"Invalid event")
        bad=s.get("truncate",False)
        path=out/"source"/f"run-{n}.mp4"
        encode(path,s,n)
        if bad:
            # +faststart keeps the sample table at the front. Remove only synthetic tail bytes.
            with path.open("r+b") as f: f.truncate(path.stat().st_size*72//100)
        row={"session_id":s["session_id"],"sequence":n,"declared_duration_s":s["seconds"],"assets":[]}
        for role in (["original","copy"] if n==2 else ["original"]):
            asset=path
            if role=="copy":
                asset=out/"derived"/"second-run-mobile.mp4"
                sp.run(FF+["-i",str(path),"-vf","scale=320:180"]+CODEC+["-crf","28",str(asset)],check=True)
            verify(asset,s,bad,role=="copy")
            size=asset.stat().st_size
            total+=size
            row["assets"].append({"role":role,"path":asset.relative_to(out).as_posix(),"bytes":size,"expected_full_decode":not bad})
            print("PASS",asset.name,"decodable prefix, broken tail" if bad else "full decode",size,"bytes")
        manifest["sessions"].append(row)
    require(total<8_000_000,"Fixture total exceeds 8 MB")
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    print(f"PASS | 4 sessions | 5 assets | {total:,} bytes | {out/'manifest.json'}")

if __name__=="__main__":
    main()
