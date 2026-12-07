"""Rebuild vector figures from the recorded recorded study analysis tables.
Run from the project root: python scripts/plot_results.py
No model calls, fabricated observations, or new significance tests.
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MPath
from matplotlib.lines import Line2D
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'; OUT=ROOT/'figures';OUT.mkdir(exist_ok=True)
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.titleweight':'bold','axes.labelcolor':'#46556B','text.color':'#122139','xtick.color':'#5C6A7E','ytick.color':'#324257','axes.edgecolor':'#D9E1E9','pdf.fonttype':42,'svg.fonttype':'none','savefig.facecolor':'white'})
INK='#122139'; TEAL='#007F83'; GOLD='#C58A26'; RED='#CB5962'; LIGHT='#EDF3F7'
methods=['direct','staged','independent_resampling','self_refine_adapted','self_debug_exec_adapted','reflexion_adapted']
labels=['Direct','Staged','Resampling','Self-Refine','Self-Debug','Reflexion']
codes=dict(zip(methods,['D','S','R','F','G','X']))
colors=dict(zip(methods,['#8593A7','#4B6DAD','#007F83','#C58A26','#8B60A3','#CB5962']))
models=['deepseek7','qwen7','qwen32']
modelnames=['DeepSeek-Coder 6.7B','Qwen2.5-Coder 7B','Qwen2.5-Coder 32B']
macro=pd.read_csv(DATA/'primary_cluster_macro.csv')
rec=pd.read_csv(DATA/'recovery_regression_summary.csv')
pairs=pd.read_csv(DATA/'recovery_regression_pairs.csv')
cost=pd.read_csv(DATA/'cost_plot_derived.csv')

def save(fig,name):
    fig.savefig(OUT/(name+'.pdf'),bbox_inches='tight',pad_inches=.12)
    fig.savefig(OUT/(name+'.svg'),bbox_inches='tight',pad_inches=.12)
    fig.savefig(OUT/(name+'.png'),dpi=300,bbox_inches='tight',pad_inches=.12)
    plt.close(fig)

fig,axes=plt.subplots(2,3,figsize=(15.4,8.0),gridspec_kw={'height_ratios':[1.08,1]})
fig.subplots_adjust(left=.10,right=.975,top=.89,bottom=.15,wspace=.50,hspace=.61)
fig.text(.035,.982,'01',fontsize=28,fontweight='bold',color=TEAL,va='top')
fig.text(.10,.977,'GENERATION AND RECOVERY',fontsize=18,fontweight='bold',va='top')
fig.text(.10,.939,'Natural: cluster mean and 95% CI   |   Recovery: conditional recovery rate',fontsize=11,color='#5C6A7E')
for j,(model,title) in enumerate(zip(models,modelnames)):
    ax=axes[0,j]; sub=macro[macro.model_id==model].set_index('method').loc[methods]
    for i,m in enumerate(methods):
        r=sub.loc[m]; x=r.cluster_macro*100
        ax.axhspan(i-.39,i+.39,color=LIGHT,alpha=.55,zorder=0)
        ax.errorbar(x,i,xerr=[[x-r.ci95_low*100],[r.ci95_high*100-x]],fmt='o',ms=8,color=colors[m],ecolor=colors[m],elinewidth=2.2,capsize=3,zorder=3)
        ax.text(40.2,i,f'{x:.1f}',va='center',ha='right',fontsize=9,fontweight='bold',color=colors[m])
    ax.set(yticks=range(6),yticklabels=labels,xlim=(-.5,41),ylim=(5.6,-.6),xticks=[0,10,20,30,40],xlabel='Behavioral success, %')
    ax.set_title(f'{chr(65+j)}   {title}',loc='left',pad=14,fontsize=12)
    ax.grid(axis='x',color='#DDE4EB',lw=.7,zorder=0)
    for sp in ax.spines.values():sp.set_visible(False)
    ax.tick_params(length=0)
    ax.text(0,-.25,'18 clusters | 340 observations per method',transform=ax.transAxes,fontsize=8.5,color='#627288')

    ax=axes[1,j]; rm=methods[2:]; cond=['syntax_truncation','oracle_flip','oracle_omission']
    matrix=np.array([[float(rec[(rec.model_id==model)&(rec.method==m)&(rec.condition==c)].iloc[0].conditional_recovery_rate)*100 for c in cond] for m in rm])
    im=ax.imshow(matrix,cmap='PuBuGn',vmin=0,vmax=100,aspect='auto')
    ax.set(xticks=range(3),xticklabels=['Syntax\ntruncation','Oracle\nflip','Oracle\nomission'],yticks=range(4),yticklabels=labels[2:])
    ax.set_title(f'{chr(68+j)}   Recovery',loc='left',pad=13,fontsize=12)
    for i in range(4):
        for k in range(3):
            count=int(rec[(rec.model_id==model)&(rec.method==rm[i])&(rec.condition==cond[k])].iloc[0].recovered)
            ax.text(k,i,f'{matrix[i,k]:.1f}%\n{count}/63',ha='center',va='center',fontsize=10,color='white' if matrix[i,k]>53 else INK,linespacing=1.5)
    ax.set_xticks(np.arange(-.5,3,1),minor=True);ax.set_yticks(np.arange(-.5,4,1),minor=True)
    ax.grid(which='minor',color='white',linewidth=3)
    ax.tick_params(which='both',length=0,pad=8)
    for sp in ax.spines.values():sp.set_visible(False)
cax=fig.add_axes([.40,.035,.28,.018]);cb=fig.colorbar(im,cax=cax,orientation='horizontal',ticks=[0,25,50,75,100]);cb.set_label('Conditional recovery rate (%)',fontsize=9)
save(fig,'results_six_panel')

fig,axs=plt.subplots(1,2,figsize=(15.4,6.6),gridspec_kw={'width_ratios':[1.02,1]})
fig.subplots_adjust(left=.04,right=.98,bottom=.23,top=.81,wspace=.22)
fig.text(.035,.98,'02',fontsize=28,fontweight='bold',color=TEAL,va='top')
fig.text(.10,.976,'OUTCOME TRANSITIONS AND RESOURCE USE',fontsize=18,fontweight='bold',va='top')
fig.text(.10,.932,'States refer to the bounded behavioral endpoint; independent semantic adjudication is not available',fontsize=10.4,color='#5C6A7E')
ax=axs[0];ax.set_title('A   Recovery: initial → selected',loc='left',pad=22,fontsize=13)
ax.set_xlim(-.12,1.12);ax.set_ylim(-.12,1.16);ax.axis('off')
N=len(pairs);counts={(bool(a),bool(b)):int(v) for (a,b),v in pairs.groupby(['initial_behavioral_success','selected_behavioral_success']).size().items()}
gap=.055;scale=(1-gap)/N
left={True:(0,756*scale),False:(756*scale+gap,1)}
right={True:(0,1117*scale),False:(1117*scale+gap,1)}
lc={k:v[0] for k,v in left.items()};rc={k:v[0] for k,v in right.items()}
for a,b,col in [(True,True,TEAL),(True,False,RED),(False,True,'#6DA99C'),(False,False,'#C6D0DC')]:
    h=counts[(a,b)]*scale; ya=lc[a];yb=rc[b];lc[a]+=h;rc[b]+=h
    verts=[(.06,ya),(.45,ya),(.55,yb),(.94,yb),(.94,yb+h),(.55,yb+h),(.45,ya+h),(.06,ya+h),(.06,ya)]
    path=MPath(verts,[MPath.MOVETO,MPath.CURVE4,MPath.CURVE4,MPath.CURVE4,MPath.LINETO,MPath.CURVE4,MPath.CURVE4,MPath.CURVE4,MPath.CLOSEPOLY])
    ax.add_patch(PathPatch(path,facecolor=col,alpha=.78,edgecolor='white',lw=.7))
    tx,ty=(.76,.385) if (a,b)==(True,False) else ((.27,.29) if (a,b)==(False,True) else (.5,(ya+yb)/2+h/2))
    ax.text(tx,ty,str(counts[(a,b)]),ha='center',va='center',fontsize=11,fontweight='bold',bbox=dict(boxstyle='round,pad=.22',fc='white',ec='none',alpha=.9))
for positions,x in [(left,0),(right,.95)]:
    for state,(lo,hi) in positions.items():ax.add_patch(plt.Rectangle((x,lo),.05,hi-lo,color=TEAL if state else '#8D9AAF'))
ax.text(.0,1.08,'INITIAL',fontsize=10,fontweight='bold');ax.text(.70,1.08,'SELECTED',fontsize=10,fontweight='bold')
ax.text(-.01,-.07,'Success 756\nFailure 2268',ha='left',va='top',fontsize=10)
ax.text(1,-.07,'Success 1117\nFailure 1907',ha='right',va='top',fontsize=10)
ax.text(.5,-.27,'482 / 2268 recovered (21.3%)\n121 / 756 regressed (16.0%)',transform=ax.transData,ha='center',fontsize=11,fontweight='bold',color=INK,linespacing=1.6)

ax=axs[1];ax.set_title('B   Natural: outcome vs. tokens',loc='left',pad=22,fontsize=13)
markers={'deepseek7':'o','qwen7':'s','qwen32':'^'}
offsets={'deepseek7':{'D':(7,-13),'S':(7,-2),'R':(8,-25),'F':(-15,-16),'G':(12,10),'X':(12,-10)},'qwen7':{'D':(7,6),'S':(-14,8),'R':(-5,12),'F':(-22,-17),'G':(12,-2),'X':(-14,22)},'qwen32':{'D':(7,5),'S':(7,2),'R':(7,4),'F':(7,-13),'G':(7,3),'X':(7,3)}}
for _,r in cost.iterrows():
    ax.scatter(r['median']/1000,r.cluster_macro*100,color=colors[r.method],marker=markers[r.model_id],s=85,edgecolor='white',linewidth=1,zorder=4)
    ax.annotate(codes[r.method],(r['median']/1000,r.cluster_macro*100),xytext=offsets[r.model_id][codes[r.method]],textcoords='offset points',fontsize=9,fontweight='bold',color=colors[r.method],arrowprops=dict(arrowstyle='-',lw=.5,color=colors[r.method],shrinkB=7))
ax.set(xscale='log',xlim=(2,36),ylim=(0,27),xlabel='Median input + output tokens, thousands (log)',ylabel='Cluster mean success (%)')
ax.set_xticks([2,5,10,20,30],labels=['2','5','10','20','30']);ax.minorticks_off();ax.grid(color='#DFE6ED',lw=.8,zorder=0)
ax.spines[['top','right']].set_visible(False)
ax.legend(handles=[Line2D([],[],color=INK,marker=markers[m],linestyle='none',label=t,markersize=7) for m,t in zip(models,['DeepSeek 6.7B','Qwen 7B','Qwen 32B'])],loc='upper left',frameon=False,fontsize=9)
fig.text(.57,.105,'D Direct   S Staged   R Resampling\nF Self-Refine   G Self-Debug   X Reflexion',fontsize=10,color='#46556B',linespacing=1.7)
fig.text(.57,.028,'Procedure costs only; observer excluded.\nAttributed costs are not additive physical costs.',fontsize=9,color='#627288')
save(fig,'transitions_cost')
print('Created 2 vector PDFs + 2 PNG previews')
