#!/usr/bin/env python3
"""
Tests for role-based access control (RBAC), absence management and registration rules.

Run: cd thesis/unilabs && python tests/test_rbac_absences.py      (or: python -m pytest tests/)

Every test builds a throw-away SQLite file and a Flask app with the real blueprints,
so the real database is never touched. Roles are simulated by writing the same session
keys that the CAS / dev login writes (schGrAcPersonID, role).
"""

import os
import sys
import tempfile

APP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app')
sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

from flask import Flask, jsonify
from flask_babel import Babel

from models import (db, init_app, Coursename, CourseLab, LabGroup, RelLabGroup, RelCourseLab, Student,
                    Professor, RelGroupProf, RelGroupStudent, RelLabStudent, StudentMissesPerGroup,
                    CourseEligibility)
import auth
from auth import PermissionMatrix
from helpers import get_student_notifications

from routes.api import api_bp

PROF_OWNER, PROF_OTHER, ADMIN_ID, STUDENT_IN, STUDENT_OUT = 100, 101, 1, 201, 202
GROUP, MAX_MISSES = 1, 3


# ----------------------------------------------------------------------------- helpers
def build_app(reg_limit='', eligible_only=None):
    """Fresh app + seeded database. eligible_only: list of AMs on the eligibility list (None = no list)."""
    path = os.path.join(tempfile.mkdtemp(), 'rbac_test.sqlite')
    app = Flask(__name__, root_path=APP_DIR)
    app.secret_key = 'test'
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + path
    init_app(app)
    Babel(app, locale_selector=lambda: 'el')

    @app.errorhandler(401)
    def _401(e):
        return jsonify({'error': 'Authentication required'}), 401

    @app.errorhandler(403)
    def _403(e):
        return jsonify({'error': 'Insufficient permissions'}), 403

    app.register_blueprint(api_bp)

    with app.app_context():
        db.create_all()
        year = auth.get_academic_year()
        db.session.add(Coursename(course_id=1, name='Course', description='d', semester='1'))
        db.session.add(CourseLab(lab_id=1, name='Lab', description='d', maxusers=10, reg_limit=reg_limit,
                                 max_misses=MAX_MISSES))
        db.session.add(LabGroup(group_id=GROUP, daytime='Mon', year=year, finalize=''))
        db.session.add(RelLabGroup(lab_id=1, group_id=GROUP))
        db.session.add(RelCourseLab(course_id=1, lab_id=1))
        for pid in (PROF_OWNER, PROF_OTHER):
            db.session.add(Professor(prof_id=pid, name=f'P{pid}', status='', office='', email='', tel=''))
        db.session.add(RelGroupProf(prof_id=PROF_OWNER, group_id=GROUP))
        for am in (STUDENT_IN, STUDENT_OUT):
            db.session.add(Student(am=am, name=f'S{am}', semester=1, pwd='', email=''))
        db.session.add(RelGroupStudent(am=STUDENT_IN, group_id=GROUP, group_reg_daymonth='1/1', group_reg_year=2026))
        db.session.add(RelLabStudent(am=STUDENT_IN, lab_id=1, misses=0, grade=0, reg_month=1, reg_year=2026,
                                     status=auth.STATUS_IN_PROGRESS))
        for am in (eligible_only or []):
            db.session.add(CourseEligibility(course_id=1, am=am))
        db.session.commit()
    return app


def login(client, user_id, role):
    with client.session_transaction() as s:
        s['schGrAcPersonID'] = user_id
        s['role'] = role


def absence_url(am=STUDENT_IN):
    return f'/api/professor/group/{GROUP}/student/{am}/absence'


def stored_absences(app, am=STUDENT_IN):
    with app.app_context():
        rec = StudentMissesPerGroup.query.filter_by(am=am, group_id=GROUP).first()
        return [d.strip() for d in rec.misses.split(',') if d.strip()] if rec else []


# ----------------------------------------------------------------------------- RBAC: permission matrix
def test_matrix_roles_and_defaults():
    m = PermissionMatrix()
    assert set(m.matrix['roles']) == {'guest', 'student', 'professor', 'admin'}
    # anything not explicitly granted is denied
    assert not m.has_permission('hacker', 'labs', 'view')
    assert not m.has_permission('admin', 'no_such_resource', 'view')
    assert not m.has_permission('admin', 'labs', 'no_such_action')


def test_matrix_expected_rules():
    m = PermissionMatrix()
    expected = {
        ('guest', 'labs', 'view'): True,
        ('guest', 'registrations', 'create'): False,
        ('student', 'registrations', 'create'): True,
        ('student', 'labs', 'edit'): False,
        ('student', 'absences', 'view_own'): True,
        ('student', 'absences', 'edit_group_absences'): False,
        ('professor', 'absences', 'edit_group_absences'): True,
        ('professor', 'registrations', 'create'): False,
        ('professor', 'user_management', 'view'): False,
        ('admin', 'user_management', 'edit_roles'): True,
        ('admin', 'registrations', 'create'): False,   # the admin does not enrol as a student
    }
    for (role, resource, action), allowed in expected.items():
        assert m.has_permission(role, resource, action) is allowed, (role, resource, action)


def test_matrix_every_listed_role_exists():
    m = PermissionMatrix()
    roles = set(m.matrix['roles'])
    for resource, actions in m.matrix['resources'].items():
        for action, who in actions.items():
            if action != 'notes':
                assert set(who) <= roles, (resource, action, who)


# ----------------------------------------------------------------------------- RBAC: HTTP level
def test_http_guest_gets_403_on_protected_api():
    app = build_app()
    c = app.test_client()
    assert c.post('/api/register-lab', json={'lab_id': 1, 'group_id': GROUP}).status_code == 403
    assert c.post(absence_url(), json={'date': '01/01/2026'}).status_code == 403


def test_http_student_cannot_edit_absences():
    app = build_app()
    c = app.test_client()
    login(c, STUDENT_IN, 'student')
    assert c.post(absence_url(), json={'date': '01/01/2026'}).status_code == 403
    assert stored_absences(app) == []


def test_http_professor_cannot_register_as_student():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    assert c.post('/api/register-lab', json={'lab_id': 1, 'group_id': GROUP}).status_code == 403


def test_http_professor_only_for_own_group():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OTHER, 'professor')                     # not assigned to the group
    assert c.post(absence_url(), json={'date': '01/01/2026'}).status_code == 403
    assert stored_absences(app) == []
    login(c, PROF_OWNER, 'professor')                     # owner
    assert c.post(absence_url(), json={'date': '01/01/2026'}).status_code == 200
    assert stored_absences(app) == ['01/01/2026']


def test_http_admin_may_edit_any_group():
    app = build_app()
    c = app.test_client()
    login(c, ADMIN_ID, 'admin')
    assert c.post(absence_url(), json={'date': '02/01/2026'}).status_code == 200


def test_http_admin_endpoint_rejects_professor():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    r = c.post('/api/admin/labs', json={'name': 'X'})
    assert r.status_code == 403


# ----------------------------------------------------------------------------- absences
def test_absence_add_append_and_duplicate():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    assert c.post(absence_url(), json={'date': '01/01/2026'}).status_code == 200
    r = c.post(absence_url(), json={'date': '08/01/2026'})
    assert r.status_code == 200 and r.get_json()['data']['absences_count'] == 2
    dup = c.post(absence_url(), json={'date': '01/01/2026'})
    assert dup.status_code == 400                          # same date twice is rejected
    assert stored_absences(app) == ['01/01/2026', '08/01/2026']


def test_absence_date_is_normalised():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    r = c.post(absence_url(), json={'date': '2026-03-05'})   # format produced by the HTML date input
    assert r.get_json()['data']['date'] == '05/03/2026'


def test_absence_student_must_belong_to_group():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    assert c.post(absence_url(STUDENT_OUT), json={'date': '01/01/2026'}).status_code == 404
    assert stored_absences(app, STUDENT_OUT) == []


def test_absence_remove():
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    c.post(absence_url(), json={'date': '01/01/2026'})
    c.post(absence_url(), json={'date': '08/01/2026'})
    assert c.delete(absence_url(), json={'date': '15/01/2026'}).status_code == 404   # not recorded
    assert c.delete(absence_url(), json={'date': '01/01/2026'}).status_code == 200
    assert stored_absences(app) == ['08/01/2026']
    assert c.delete(absence_url(), json={'date': '08/01/2026'}).status_code == 200
    assert stored_absences(app) == []                       # last absence removes the record


def test_notification_thresholds():
    """info below max-1 absences, warning at max-1, critical at max (max_misses = 3)."""
    app = build_app()
    c = app.test_client()
    login(c, PROF_OWNER, 'professor')
    seen = []
    for i, day in enumerate(['01/01/2026', '08/01/2026', '15/01/2026'], start=1):
        c.post(absence_url(), json={'date': day})
        with app.app_context():
            n = get_student_notifications(STUDENT_IN)[0]
        seen.append((n['absences'], n['type'], n['is_critical']))
    assert seen == [(1, 'info', False), (2, 'warning', False), (3, 'warning', True)]


def test_student_without_absences_has_no_notification():
    app = build_app()
    with app.app_context():
        assert get_student_notifications(STUDENT_IN) == []


# ----------------------------------------------------------------------------- registration rules
def test_registration_requires_eligibility_when_list_exists():
    app = build_app(eligible_only=[STUDENT_IN])             # STUDENT_OUT is not on the list
    c = app.test_client()
    login(c, STUDENT_OUT, 'student')
    assert c.post('/api/register-lab', json={'lab_id': 1, 'group_id': GROUP}).status_code == 403
    with app.app_context():
        assert RelGroupStudent.query.filter_by(am=STUDENT_OUT).count() == 0


def test_registration_open_for_everyone_without_list():
    app = build_app()
    c = app.test_client()
    login(c, STUDENT_OUT, 'student')
    r = c.post('/api/register-lab', json={'lab_id': 1, 'group_id': GROUP})
    assert r.status_code == 200 and r.get_json()['success']


def test_registration_rejected_after_deadline():
    app = build_app(reg_limit='01/01/2000')
    c = app.test_client()
    login(c, STUDENT_OUT, 'student')
    r = c.post('/api/register-lab', json={'lab_id': 1, 'group_id': GROUP})
    assert r.status_code == 400 and not r.get_json()['success']
    with app.app_context():
        assert RelGroupStudent.query.filter_by(am=STUDENT_OUT).count() == 0


def test_double_registration_same_group_rejected():
    app = build_app()
    c = app.test_client()
    login(c, STUDENT_IN, 'student')                         # already enrolled in GROUP
    r = c.post('/api/register-lab', json={'lab_id': 1, 'group_id': GROUP})
    assert r.status_code == 400
    with app.app_context():
        assert RelGroupStudent.query.filter_by(am=STUDENT_IN, group_id=GROUP).count() == 1


# ----------------------------------------------------------------------------- runner
if __name__ == '__main__':
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f'PASS  {name}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL  {name}  {e!r}')
        except Exception as e:                              # unexpected error in the test itself
            failed += 1
            print(f'ERROR {name}  {type(e).__name__}: {e}')
    print(f'\n{len(tests) - failed}/{len(tests)} passed')
    sys.exit(1 if failed else 0)
