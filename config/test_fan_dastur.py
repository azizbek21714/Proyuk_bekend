"""Fan dasturlari: mudir yuklaydi, o'qituvchi (kafedra a'zosi yoki rejasida fan bor) ko'radi, begona ko'rmaydi."""
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.academics.models import FanDasturi, Subject
from apps.accounts.models import User
from apps.core.files import MemoryFileStorage, set_file_storage
from apps.core.testing import StoreTestCase
from apps.departments.models import OTM, Department, Faculty
from apps.teachers.models import Teacher
from apps.workload.models import Reja

BASE = '/api/crud/fan-dasturlari/'


class FanDasturiTests(StoreTestCase):
    def setUp(self):
        self.storage = MemoryFileStorage()
        set_file_storage(self.storage)
        self.client = APIClient()
        otm = OTM.objects.create(name='U')
        fac = Faculty.objects.create(name='KIF', otm=otm)
        self.dep = Department.objects.create(name='Multimedia', faculty=fac)
        self.other_dep = Department.objects.create(name='Optika', faculty=fac)
        self.fan = Subject.objects.create(name='Multimedia dizayn', department=self.dep)
        self.other_fan = Subject.objects.create(name='Optika asoslari', department=self.other_dep)
        self.mudir, mudir_t = self._teacher('mudir', self.dep)
        self.dep.head_of_department = mudir_t
        self.dep.save()
        self.oqit, _ = self._teacher('oqit', self.dep)
        self.begona, begona_t = self._teacher('begona', self.other_dep)
        self.other_mudir, om_t = self._teacher('omudir', self.other_dep)
        self.other_dep.head_of_department = om_t
        self.other_dep.save()
        # Begona o'qituvchining rejasida shu kafedra fani bor — u ham dasturni ko'radi
        Reja.objects.create(teacher=begona_t, department=self.other_dep, oquv_yili='2026-2027',
                            data={'variants': {'rate_1': {'fanlar': [{'id': f'lesson:{self.other_fan.id}:kuzgi:1:maruza'}]}}})

    def tearDown(self):
        set_file_storage(None)

    def _teacher(self, name, dep):
        user = User.objects.create_user(name, email=f'{name}@t.test', password='x')
        t = Teacher.objects.create(user=user, full_name=name.title(), email=user.email)
        dep.teachers.add(t)
        return user, t

    def as_(self, user):
        self.client.force_authenticate(user)
        return self.client

    def upload(self, user, fan, name='dastur.pdf'):
        f = SimpleUploadedFile(name, b'%PDF-1.4 test', content_type='application/pdf')
        return self.as_(user).post(f'{BASE}{fan.id}/', {'file': f}, format='multipart')

    def test_head_uploads_and_replaces(self):
        r = self.upload(self.mudir, self.fan)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data['nomi'], 'dastur.pdf')
        first_path = FanDasturi.objects.get(subject_id=self.fan.id).path
        self.assertEqual(self.upload(self.mudir, self.fan, 'yangi.docx').status_code, 200)
        self.assertEqual(FanDasturi.objects.filter(subject_id=self.fan.id).count(), 1)
        self.assertNotIn(first_path, self.storage.files)   # eski fayl o'chirildi

    def test_only_own_head_can_upload(self):
        self.assertEqual(self.upload(self.oqit, self.fan).status_code, 403)
        self.assertEqual(self.upload(self.other_mudir, self.fan).status_code, 403)
        bad = SimpleUploadedFile('x.exe', b'MZ', content_type='application/octet-stream')
        r = self.as_(self.mudir).post(f'{BASE}{self.fan.id}/', {'file': bad}, format='multipart')
        self.assertEqual(r.status_code, 400)

    def test_teachers_see_own_department_and_plan_subjects(self):
        self.upload(self.mudir, self.fan)
        self.upload(self.other_mudir, self.other_fan)
        ids = lambda u: {r['fanId'] for r in self.as_(u).get(BASE).data}  # noqa: E731
        self.assertEqual(ids(self.oqit), {self.fan.id})
        self.assertEqual(ids(self.begona), {self.other_fan.id})
        r = self.as_(self.oqit).get(f'{BASE}{self.fan.id}/fayl/')
        self.assertEqual((r.status_code, r.content), (200, b'%PDF-1.4 test'))
        self.assertEqual(self.as_(self.oqit).get(f'{BASE}{self.other_fan.id}/fayl/').status_code, 404)

    def test_delete(self):
        self.upload(self.mudir, self.fan)
        self.assertEqual(self.as_(self.oqit).delete(f'{BASE}{self.fan.id}/').status_code, 403)
        self.assertEqual(self.as_(self.mudir).delete(f'{BASE}{self.fan.id}/').status_code, 204)
        self.assertFalse(FanDasturi.objects.filter(subject_id=self.fan.id).exists())
        self.assertEqual(self.storage.files, {})
