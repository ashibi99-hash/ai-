import os
import re
from typing import Any, Optional
from urllib.parse import quote
from bs4 import BeautifulSoup
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
import httpx
from pydantic import BaseModel

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
  question: str
  selectedPlace: Optional[str] = None
  places: list[dict[str, Any]] = []


def normalize(text: str) -> str:
  return re.sub(r"[\s·.,!?~。]", "", text.lower())


def find_local_place_info(
    question: str, selected_place: Optional[str], places: list[dict[str, Any]]
) -> str:
  """HTML에서 전달받은 건물·호실 안내 데이터를 우선 검색합니다."""
  q = normalize(question)

  if selected_place:
    for p in places:
      if p.get("name") == selected_place and (
          normalize(selected_place) in q or "소개" in q
      ):
        return (
            f"📍 [{p['name']}] ({p.get('position', '')})\n{p.get('info', '')}"
        )

  matched = []
  for p in places:
    name = p.get("name", "")
    if normalize(name) in q:
      matched.append(f"📍 [{name}] ({p.get('position', '')})\n{p.get('info', '')}")
  if matched:
    return "\n\n".join(matched)

  broad_terms = {
      "생활관",
      "기숙사",
      "학생회관",
      "기념관",
      "운동시설",
      "체육시설",
      "경기장",
      "광장",
      "센터",
      "강의실",
  }
  for p in places:
    for kw in p.get("keywords", []):
      n_kw = normalize(kw)
      if n_kw and n_kw not in broad_terms and n_kw in q:
        matched.append(
            f"📍 [{p['name']}] ({p.get('position', '')})\n{p.get('info', '')}"
        )
        break
  if matched:
    return "\n\n".join(matched)

  return ""


async def scrape_topic_from_stu(question: str, keyword: str) -> str:
  """질문 의도(공지사항, 학사일정, 교통편, 연락처, 일반검색)에 맞춰 stu.ac.kr 페이지를 정밀 크롤링합니다."""
  q = normalize(question)
  headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

  async with httpx.AsyncClient(
      timeout=8.0, follow_redirects=True, verify=False
  ) as client:
    # 1. 공지사항 관련 질문
    if any(w in q for w in ["공지", "소식", "알림", "장학", "모집"]):
      items = []
      urls = [
          "https://www.stu.ac.kr",
          "https://ecampus.stu.ac.kr/mod/ubboard/view.php?id=1",
      ]
      for url in urls:
        try:
          res = await client.get(url, headers=headers)
          if res.status_code != 200:
            continue
          soup = BeautifulSoup(res.text, "html.parser")
          for a in soup.find_all("a"):
            title = " ".join(a.get_text().split())
            if (
                12 <= len(title) <= 90
                and any(
                    k in title
                    for k in [
                        "안내",
                        "모집",
                        "장학",
                        "신청",
                        "공고",
                        "일정",
                        "선발",
                        "수강",
                        "학년도",
                    ]
                )
                and title not in items
            ):
              items.append(title)
            if len(items) >= 6:
              break
        except Exception:
          continue

      if items:
        return "📢 서울신학대학교(stu.ac.kr) 최신 공지·주요 안내:\n" + "\n".join(
            f"• {t}" for t in items
        )

    # 2. 학사일정 관련 질문
    if any(
        w in q
        for w in [
            "학사일정",
            "일정",
            "개강",
            "종강",
            "방학",
            "수강신청",
            "시험기간",
            "휴학",
            "복학",
        ]
    ):
      schedules = []
      urls = [
          "https://chedu.stu.ac.kr:8443/m/CmsHome/hsif.eznic",
          "https://stu.ac.kr",
      ]
      for url in urls:
        try:
          res = await client.get(url, headers=headers)
          if res.status_code != 200:
            continue
          soup = BeautifulSoup(res.text, "html.parser")
          for tag in soup(["script", "style", "header", "footer", "nav"]):
            tag.decompose()
          for el in soup.find_all(["tr", "li", "p", "dd"]):
            txt = " ".join(el.get_text().split())
            if (
                re.search(r"\d{1,2}\s*[./월]\s*\d{1,2}", txt)
                and 10 <= len(txt) <= 140
            ):
              if txt not in schedules:
                schedules.append(txt)
            if len(schedules) >= 6:
              break
        except Exception:
          continue

      if schedules:
        return (
            "📅 서울신학대학교(stu.ac.kr) 학사일정 안내:\n"
            + "\n".join(f"• {s}" for s in schedules)
            + "\n\n※ 세부 학사일정은 STU 포털시스템 및 학교 홈페이지 학사안내에서"
            " 확인하실 수 있습니다."
        )

    # 3. 교통편 / 찾아오시는 길 관련 질문
    if any(
        w in q
        for w in [
            "교통",
            "버스",
            "지하철",
            "소사역",
            "부천역",
            "오시는길",
            "가는길",
            "위치",
            "주소",
            "셔틀",
        ]
    ):
      extra = []
      try:
        res = await client.get("https://rent.stu.ac.kr/", headers=headers)
        if res.status_code == 200:
          soup = BeautifulSoup(res.text, "html.parser")
          for el in soup.find_all(["p", "li", "td"]):
            txt = " ".join(el.get_text().split())
            if (
                any(k in txt for k in ["소사역", "부천역", "버스", "호현로"])
                and 10 <= len(txt) <= 160
            ):
              if txt not in extra:
                extra.append(txt)
      except Exception:
        pass

      base_transport = (
          "🚌 서울신학대학교 찾아오시는 길 (stu.ac.kr 안내):\n• 주소: [14754]"
          " 경기도 부천시 소사구 호현로 489번길 52 (소사본동)\n• 지하철 1호선·서해선"
          " 소사역 하차: 도보 약 10~15분 또는 마을버스·시내버스 이용 (부천세종병원"
          " 방면)\n• 지하철 1호선 부천역 하차: 남부역 광장에서 시내버스 이용 후"
          " 서울신학대학교(부천세종병원) 정류장 하차"
      )
      if extra:
        base_transport += "\n" + "\n".join(f"• {e}" for e in extra[:3])
      return base_transport

    # 4. 전화번호 / 연락처 / 부서 문의
    if any(w in q for w in ["전화", "연락처", "번호", "문의", "대관"]):
      phones = []
      for url in ["https://www.stu.ac.kr", "https://sanhak.stu.ac.kr/"]:
        try:
          res = await client.get(url, headers=headers)
          if res.status_code != 200:
            continue
          soup = BeautifulSoup(res.text, "html.parser")
          for el in soup.find_all(["p", "li", "td", "span"]):
            txt = " ".join(el.get_text().split())
            if re.search(r"032[-) ]?340[- ]?\d{4}", txt) and len(txt) <= 120:
              if txt not in phones:
                phones.append(txt)
            if len(phones) >= 5:
              break
        except Exception:
          continue

      phone_msg = (
          "☎️ 서울신학대학교 주요 연락처 안내 (stu.ac.kr):\n• 대표/총무처 대관문의:"
          " 032-340-9171\n• 산학협력단 대표번호: 032-340-9305"
      )
      if phones:
        phone_msg += "\n" + "\n".join(f"• {p}" for p in phones[:4])
      return phone_msg

    # 5. 일반 키워드 통합검색 (학과, 도서관, 포털, 기타 학교 정보)
    found_texts = []
    search_urls = [
        f"https://stu.ac.kr{quote(keyword)}",
        "https://www.stu.ac.kr",
    ]
    for url in search_urls:
      try:
        res = await client.get(url, headers=headers)
        if res.status_code != 200:
          continue
        soup = BeautifulSoup(res.text, "html.parser")
        for tag in soup(["script", "style", "header", "footer", "nav"]):
          tag.decompose()
        for el in soup.find_all(["a", "p", "li", "td", "dd"]):
          text = " ".join(el.get_text().split())
          if keyword in text and 10 <= len(text) <= 180:
            if text not in found_texts:
              found_texts.append(text)
          if len(found_texts) >= 4:
            break
      except Exception:
        continue

    if found_texts:
      return f"🌐 서울신학대학교 홈페이지(stu.ac.kr) '{keyword}' 검색 결과:\n" + "\n".join(
          f"• {item}" for item in found_texts
      )

  return ""


@app.get("/")
def serve_home():
  html_path = os.path.join(os.path.dirname(__file__), "index.html")
  return FileResponse(html_path)


@app.get("/campus-map")
def serve_campus_map():
  img_path = os.path.join(os.path.dirname(__file__), "campus_map.png")
  return FileResponse(img_path)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
  return Response(status_code=204)


@app.post("/api/campus-chat")
async def campus_chat(req: ChatRequest):
  question = req.question.strip()
  keyword = req.selectedPlace or (
      question.replace("소개해 줘", "")
      .replace("소개해줘", "")
      .replace("알려줘", "")
      .replace("알려 줘", "")
      .replace("어디에 있어?", "")
      .replace("어디 있어?", "")
      .replace("뭐 있어?", "")
      .strip()
  )
  if not keyword:
    keyword = question

  # 1단계: 캠퍼스 지도 건물 정보 검색
  base_info = find_local_place_info(question, req.selectedPlace, req.places)

  # 2단계: stu.ac.kr 주제별 정밀 크롤링 (공지, 학사일정, 교통, 연락처, 통합검색)
  web_info = await scrape_topic_from_stu(question, keyword)

  parts = []
  if base_info:
    parts.append(base_info)
  if web_info:
    parts.append(web_info)

  if parts:
    return {"answer": "\n\n────────────────────\n\n".join(parts)}

  return {
      "answer": (
          f"'{keyword}'에 대한 정보를 홈페이지에서 바로 찾지 못했어요.\n\n이렇게"
          " 질문해 보시면 더 정확히 찾아드릴 수 있어요:\n• 최신 공지사항"
          " 알려줘\n• 이번 학기 학사일정 알려줘\n• 소사역에서 학교 가는 길"
          " 알려줘\n• 교무처/총무처 전화번호 알려줘\n• 백주년 기념관(도서관)"
          " 소개해 줘"
      )
  }
