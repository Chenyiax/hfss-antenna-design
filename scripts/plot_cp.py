#!/usr/bin/env python
"""Plot sealed full-wave CP evidence and native evaluated geometry."""
import argparse
import csv
import json
import math
from pathlib import Path

from results import analyze
from specification import normalize, SpecError


def plot(run, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    root=Path(run).resolve()
    out=Path(output).resolve()
    if out.exists():
        raise SpecError("Use a new figure directory")
    spec=normalize(json.loads((root/"design_spec.json").read_text(encoding="utf-8-sig")))
    metrics=analyze(spec,root)
    if not metrics.get("provenance",{}).get("identity_verified"):
        raise SpecError("Figures require sealed native result evidence")
    state=json.loads((root/"aedt_status.json").read_text(encoding="utf-8-sig"))
    out.mkdir(parents=True)
    plt.rcParams.update({"font.size":10,"axes.grid":True,"grid.alpha":.2,
                         "axes.spines.top":False,"axes.spines.right":False})
    samples=metrics["circular_polarization"].get("dense",
                                                metrics["circular_polarization"].get("band"))
    if not samples:
        raise SpecError("Full-band field samples required")
    fs=[x["frequency_ghz"] for x in samples]
    targets=spec["targets"]
    matching=metrics.get("dense_matching",metrics["cp_matching"]["band"])
    mf=[x["frequency_ghz"] for x in matching]
    dbvswr=[20*math.log10(x["vswr_linear"]) for x in matching]
    fig,axes=plt.subplots(3,2,figsize=(11,10),layout="constrained")
    axes[0,0].plot(mf,dbvswr,"o-",ms=3,label="HFSS dB(VSWR)")
    axes[0,0].axhline(targets["band_vswr_db_max"],color="#d04a37",ls="--",label="Band limit")
    axes[0,0].scatter([spec["frequency_ghz"]],[metrics["native_vswr_db_at_target"]],
                      marker="*",s=110,c="#122a46",label="LastAdaptive")
    axes[0,0].axhline(targets["vswr_db_max"],color="#b47c28",ls=":",label="Center limit")
    axes[0,0].set_ylabel("dB(VSWR), dB");axes[0,0].legend(fontsize=8)
    axes[0,1].plot(fs,[x["rhcp"] for x in samples],"o-",ms=3,color="#267975")
    axes[0,1].axhline(targets["band_rhcp_gain_dbi"],color="#d04a37",ls="--")
    axes[0,1].set_ylabel("Broadside RHCP realized gain, dBic")
    axes[1,0].plot(fs,[x["axial_db"] for x in samples],"o-",ms=3,color="#6954a4")
    axes[1,0].axhline(targets["band_axial_ratio_db_max"],color="#d04a37",ls="--")
    axes[1,0].axhline(targets["axial_ratio_db_max"],color="#b47c28",ls=":")
    axes[1,0].set_ylabel("Broadside axial ratio, dB")
    axes[1,1].plot(fs,[100*x["rad_eff"] for x in samples],"o-",ms=3,color="#267975",label="Radiation")
    axes[1,1].plot(fs,[100*x["total_eff"] for x in samples],"-",color="#759cc2",label="Total")
    axes[1,1].axhline(100*targets["band_radiation_efficiency_min"],color="#d04a37",ls="--")
    axes[1,1].set_ylabel("Efficiency, %");axes[1,1].legend(fontsize=8)
    axes[2,0].plot(fs,[x["front_to_back_db"] for x in samples],"o-",ms=3,color="#6954a4")
    axes[2,0].axhline(targets["band_front_to_back_db"],color="#d04a37",ls="--",label="Band limit")
    axes[2,0].axhline(targets["front_to_back_db"],color="#b47c28",ls=":",label="Center limit")
    axes[2,0].set_ylabel("Axial front/back, dB");axes[2,0].legend(fontsize=8)
    axes[2,1].plot(mf,[x["resistance_ohm"] for x in matching],"o-",ms=3,label="Resistance")
    axes[2,1].plot(mf,[x["reactance_ohm"] for x in matching],"o-",ms=3,label="Reactance")
    axes[2,1].axhline(spec["impedance_ohm"],color="#b47c28",ls=":",label="Reference resistance")
    axes[2,1].axhline(0,color="#93928b",lw=.8)
    axes[2,1].set_ylabel("Input impedance, ohm");axes[2,1].legend(fontsize=8)
    for ax in axes.flat:
        ax.set_xlabel("Frequency, GHz")
        ax.set_xlim(fs[0],fs[-1])
    fig.suptitle(spec["name"]+" | actual HFSS samples | "+metrics["acceptance"],fontsize=12)
    fig.savefig(out/"band_performance.png",dpi=180);plt.close(fig)

    d=spec["dimensions_mm"]
    fig,axes=plt.subplots(1,2,figsize=(11.5,5.8),layout="constrained")
    ax=axes[0]
    ax.add_patch(Rectangle((-d["board_width"]/2,-d["board_length"]/2),
                           d["board_width"],d["board_length"],fc="#f3f0e6",ec="#93928b"))
    for name,edges in state.get("feed_edges_mm",{}).items():
        for endpoints in edges:
            if len(endpoints)==2:
                p,q=[[float(v) for v in point] for point in endpoints]
                ax.plot([p[0],q[0]],[p[1],q[1]],color="#b7862a",lw=1.2)
    mirror=-1 if spec["mirror_x"] else 1
    sc=d["slot_displacement"] if spec["aperture_layout"]=="separated" else 0
    for xy,w,h in (((-sc-d["slot_length"]/2,-d["slot_width"]/2),d["slot_length"],d["slot_width"]),
                   ((-d["slot_width"]/2,sc-d["slot_length"]/2),d["slot_width"],d["slot_length"])):
        x,y=xy
        if mirror==-1:x=-x-w
        ax.add_patch(Rectangle((x,y),w,h,fc="#e667562a",ec="#c44232",ls="--",lw=1.2))
    pb=state["port_bounds_mm"]
    ax.plot(pb[:2],[pb[2],pb[2]],color="#245c9f",lw=3,label="Port1")
    ax.set_aspect("equal");ax.set_title("Native evaluated feed boundary and ground apertures")
    ax.set_xlabel("X, mm");ax.set_ylabel("Y, mm");ax.legend(loc="upper left",fontsize=8)
    ax=axes[1];hf,hl,hu=[spec["layers"][k]["thickness_mm"] for k in ("feed","lower","upper")]
    zg=hf;zl=hf+d["lower_gap"]+hl;zu=zl+d["upper_gap"]+hu
    bw=d["board_width"]
    ax.add_patch(Rectangle((-bw/2,0),bw,hf,fc="#c4d6e4",ec="#66839b"))
    ax.add_patch(Rectangle((-bw/2,zl-hl),bw,hl,fc="#c4d6e4",ec="#66839b"))
    ax.add_patch(Rectangle((-bw/2,zu-hu),bw,hu,fc="#c4d6e4",ec="#66839b"))
    for z,width,label in ((-d["reflector_gap"],bw,"Reflector"),(zg,bw,"Aperture ground"),
                           (zl,d["lower_side"],"Driven patch"),(zu,d["upper_side"],"Parasitic patch")):
        ax.plot([-width/2,width/2],[z,z],color="#b7862a",lw=2)
        ax.text(0,z+.12,label,ha="center",va="bottom",fontsize=8)
    ax.set_xlim(-bw*.55,bw*.55);ax.set_ylim(-d["reflector_gap"]-1,zu+2)
    ax.set_xlabel("X, mm");ax.set_ylabel("Z, mm")
    ax.set_title("Nominal layer section (vertical scale expanded)")
    fig.suptitle("Single external port | separate radiators form one antenna element",fontsize=12)
    fig.savefig(out/"geometry.png",dpi=180);plt.close(fig)
    (out/"source.json").write_text(json.dumps(dict(
        run=str(root),acceptance=metrics["acceptance"],source_evidence_manifest=str(root/"evidence_manifest.json"),
        note="Plots show nominal model and sampled full-wave data; numerical certification is reported separately."),
        ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run")
    p.add_argument("--output",required=True)
    a=p.parse_args()
    try:print(plot(a.run,a.output))
    except (ValueError,OSError,KeyError) as exc:p.exit(2,str(exc)+"\n")


if __name__=="__main__":main()
