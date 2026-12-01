"""Fan dasturlari: kafedra mudiri har bir fanga dastur faylini yuklaydi, o'qituvchilar ko'radi.

GET    /api/crud/fan-dasturlari/?kafedraId=&ids=1,2   — ko'rinadigan fanlarning dasturlari (meta, faylsiz)
POST   /api/crud/fan-dasturlari/<fanId>/              — yuklash yoki almashtirish (multipart: file)
DELETE /api/crud/fan-dasturlari/<fanId>/              — o'chirish
GET    /api/crud/fan-dasturlari/<fanId>/fayl/         — faylni olish
Yozish: administrator yoki shu kafedraning mudiri. O'qish: hudud rahbarlari, fan kafedrasidagi
o'qituvchilar va rejasida shu fan bor o'qituvchi.
"""
import mimetypes
import os
import uuid
from urllib.parse import quote

from django.http import HttpResponse
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounts.roles import user_scope
from apps.core.files import FileStorageError, get_file_storage

ALLOWED_EXT = {'.pdf', '.doc', '.docx'}
MAX_FILE = 20 * 1024 * 1024


def _err(msg, code=status.HTTP_400_BAD_REQUEST):
    return Response({'detail': msg}, status=code)


def _reja_subject_ids(teacher_id):
    """O'qituvchi rejalaridagi fanlar (rejada fan "lesson:<fanId>:..." ko'rinishida saqlanadi)."""
    from apps.workload.models import Reja
    ids = set()
    for reja in Reja.objects.filter(teacher_id=teacher_id):
        data = reja.data or {}
        variants = list((data.get('variants') or {}).values()) or [data]
        for variant in variants:
            for fan in (variant or {}).get('fanlar') or []:
                parts = str(fan.get('id') or '').split(':')
                if len(parts) > 1 and parts[0] == 'lesson' and parts[1].isdigit():
                    ids.add(int(parts[1]))
    return ids


class _Access:
    """Foydalanuvchi qaysi fanlarning dasturini ko'ra yoki yuklay oladi."""

    def __init__(self, user):
        from apps.teachers.views import teacher_departments
        self.scope = user_scope(user)
        self.own_deps = set()
        self.reja_ids = set()
        if self.scope.teacher_id:
            self.own_deps = set(teacher_departments().get(self.scope.teacher_id, []))
            self.reja_ids = _reja_subject_ids(self.scope.teacher_id)

    def can_read(self, subject):
        s = self.scope
        return (s.is_admin or subject.department_id in s.department_ids
                or subject.department_id in self.own_deps or subject.id in self.reja_ids)

    def can_write(self, subject):
        s = self.scope
        return s.is_admin or (s.role == 'kafedra_mudiri' and subject.department_id in s.department_ids)


def _meta(d):
    return {'fanId': d.subject_id, 'nomi': d.nomi, 'hajm': d.hajm, 'mime': d.mime,
            'yuklangan': d.edited_at.isoformat() if d.edited_at else None}


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def fan_dasturlari(request):
    from apps.academics.models import FanDasturi, Subject
    access = _Access(request.user)
    p = request.query_params
    ids = {int(x) for x in str(p.get('ids') or '').split(',') if x.strip().isdigit()}
    kafedra = int(p['kafedraId']) if str(p.get('kafedraId') or '').isdigit() else None
    subjects = {s.id: s for s in Subject.objects.all()}
    rows = []
    for d in FanDasturi.objects.all():
        subject = subjects.get(d.subject_id)
        if subject is None or not access.can_read(subject):
            continue
        if ids and d.subject_id not in ids:
            continue
        if kafedra is not None and subject.department_id != kafedra:
            continue
        rows.append(_meta(d))
    return Response(rows)


@api_view(['POST', 'DELETE'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def fan_dasturi(request, pk):
    from apps.academics.models import FanDasturi, Subject
    subject = Subject.objects.filter(pk=pk).first()
    if subject is None:
        return _err('Fan topilmadi.', status.HTTP_404_NOT_FOUND)
    if not _Access(request.user).can_write(subject):
        return _err("Fan dasturini shu kafedra mudiri yuklaydi.", status.HTTP_403_FORBIDDEN)
    storage = get_file_storage()
    old = FanDasturi.objects.filter(subject_id=subject.id).first()

    if request.method == 'DELETE':
        if old is None:
            return _err('Dastur yuklanmagan.', status.HTTP_404_NOT_FOUND)
        storage.delete([old.path])
        old.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    f = request.FILES.get('file')
    if f is None:
        return _err("Fayl tanlanmadi.")
    ext = os.path.splitext(f.name or '')[1].lower()
    if ext not in ALLOWED_EXT:
        return _err("Fan dasturi PDF yoki Word (doc, docx) fayl bo'lishi kerak.")
    if f.size > MAX_FILE:
        return _err("Fayl hajmi 20 MB dan oshmasligi kerak.")
    mime = mimetypes.types_map.get(ext) or f.content_type or 'application/octet-stream'
    path = f'fan-dasturlari/{subject.id}/{uuid.uuid4().hex}{ext}'
    try:
        storage.upload(path, f.read(), mime)
    except FileStorageError as exc:
        return _err(str(exc), status.HTTP_502_BAD_GATEWAY)
    if old is not None:
        storage.delete([old.path])
        d = old
    else:
        d = FanDasturi(subject_id=subject.id)
    d.department_id = subject.department_id
    d.path, d.nomi, d.hajm, d.mime = path, f.name, f.size, mime
    d.yuklovchi_id = request.user.id
    d.save()
    return Response(_meta(d), status=status.HTTP_200_OK if old else status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def fan_dasturi_fayl(request, pk):
    from apps.academics.models import FanDasturi, Subject
    subject = Subject.objects.filter(pk=pk).first()
    d = FanDasturi.objects.filter(subject_id=pk).first()
    if subject is None or d is None or not _Access(request.user).can_read(subject):
        return _err('Topilmadi.', status.HTTP_404_NOT_FOUND)
    try:
        content = get_file_storage().download(d.path)
    except FileStorageError as exc:
        return _err(str(exc), status.HTTP_404_NOT_FOUND)
    response = HttpResponse(content, content_type=d.mime or 'application/octet-stream')
    response['Content-Disposition'] = f"inline; filename*=UTF-8''{quote(d.nomi or 'fan-dasturi')}"
    return response
