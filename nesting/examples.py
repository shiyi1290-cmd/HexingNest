"""Bundled, editable demonstration projects, not a substitute for the solver."""
from .model import Part, Project, Plan, Placement, rectangle

ELBOW = [(0,0),(60,0),(60,40),(30,40),(30,80),(0,80)]


def elbow():
    p = Project(100,90,1,4,2,[Part("L","直角件",ELBOW,2,(0,180))])
    return p,Plan(0,[Placement("L",1,1,4,4,0),Placement("L",2,1,36,6,180)])


def demo():
    # Six full-height interlocks and three filler sizes. Dimensions in mm.
    parts = [
        Part("a","直角支架",ELBOW,4,(0,180)),
        Part("b","阶梯侧板",[(0,0),(75,0),(75,30),(48,30),(48,54),(0,54)],2),
        Part("c","长方压板",rectangle(55,26),3),
        Part("d","小垫片",rectangle(24,21),2),
        Part("e","连接条",rectangle(36,80),2),
    ]
    p = Project(280,190,1,8,2,parts)
    poses = [
        ("a",1,8,100,0), ("a",2,40,102,180),
        ("a",3,8,16,0), ("a",4,40,18,180),
        ("b",1,102,128,0), ("d",1,152,161,0),
        ("b",2,102,72,0), ("d",2,152,105,0),
        ("c",1,102,44,0),("c",2,102,16,0),("c",3,159,15,90),
        ("e",1,187,102,0),("e",2,187,20,0),
    ]
    return p,Plan(0,[Placement(uid,i,1,x,y,a) for uid,i,x,y,a in poses])


def photos():
    return Project(210,297,2,5,2, [Part("photo","证件照占位",rectangle(35,49),26,(0,))])
