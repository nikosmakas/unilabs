#!/usr/bin/env python3
"""
Concurrency test for lab-group enrollment (capacity must never be exceeded).

Run: cd thesis/unilabs && python tests/test_enrollment_concurrency.py [num_threads]

N threads try to register at the same moment into a group with capacity CAP.
Expected: exactly CAP registrations succeed, the rest fail with 'group_full'.
Uses a throw-away SQLite file, never the real database.
"""

import collections
import os
import sys
import tempfile
import threading

APP_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'app')
sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

from flask import Flask
from models import (db, init_app, CourseLab, LabGroup, RelLabGroup, RelCourseLab,
                    Coursename, Student, RelGroupStudent, RelLabStudent)
import auth

CAP = 3


def build_app():
    path = os.path.join(tempfile.mkdtemp(), 'concurrency_test.sqlite')
    app = Flask(__name__)
    app.secret_key = 'test'
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + path
    init_app(app)
    return app


def seed(app, n_students):
    with app.app_context():
        db.create_all()
        year = auth.get_academic_year()
        db.session.add(Coursename(course_id=1, name='C', description='d', semester='1'))
        db.session.add(CourseLab(lab_id=1, name='L', description='d', maxusers=CAP, reg_limit='', max_misses=3))
        for gid in (1, 2):
            db.session.add(LabGroup(group_id=gid, daytime=f'Day{gid}', year=year, finalize=''))
            db.session.add(RelLabGroup(lab_id=1, group_id=gid))
        db.session.add(RelCourseLab(course_id=1, lab_id=1))
        for am in range(1, n_students + 1):
            db.session.add(Student(am=am, name=f's{am}', semester=1, pwd='', email=''))
        db.session.commit()


def run_parallel(app, jobs):
    """Run callables in parallel threads, released together by a barrier."""
    barrier = threading.Barrier(len(jobs))
    results = []

    def worker(job):
        with app.test_request_context('/'):
            barrier.wait()
            results.append(job())

    threads = [threading.Thread(target=worker, args=(j,)) for j in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_concurrent_registration(n=12):
    app = build_app()
    seed(app, n)
    results = run_parallel(app, [lambda am=am: auth.register_student_to_lab(am, 1, 1) for am in range(1, n + 1)])
    with app.app_context():
        group_rows = RelGroupStudent.query.filter_by(group_id=1).count()
        lab_rows = RelLabStudent.query.filter_by(lab_id=1).count()
    ok = sum(1 for r in results if r[0])
    errors = collections.Counter(r[2].get('error_type') for r in results if not r[0])
    print(f'registration: capacity={CAP} threads={n} succeeded={ok} group_rows={group_rows} '
          f'lab_rows={lab_rows} rejected={dict(errors)}')
    assert ok == CAP and group_rows == CAP and lab_rows == CAP


def test_concurrent_group_change(n=8):
    app = build_app()
    seed(app, n)
    with app.app_context():                       # everybody starts in group 2 (n <= 8 > CAP, so fill without the guard)
        for am in range(1, n + 1):
            db.session.add(RelGroupStudent(am=am, group_id=2, group_reg_daymonth='1/1', group_reg_year=2026))
            db.session.add(RelLabStudent(am=am, lab_id=1, misses=0, grade=0, reg_month=1, reg_year=2026,
                                         status=auth.STATUS_IN_PROGRESS))
        db.session.commit()
    results = run_parallel(app, [lambda am=am: auth.change_student_group(am, 2, 1, 1) for am in range(1, n + 1)])
    with app.app_context():
        in_target = RelGroupStudent.query.filter_by(group_id=1).count()
    ok = sum(1 for r in results if r[0])
    print(f'group change: capacity={CAP} threads={n} moved={ok} rows_in_target={in_target}')
    assert ok == CAP and in_target == CAP


if __name__ == '__main__':
    threads = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    test_concurrent_registration(threads)
    test_concurrent_group_change(8)
    print('OK - capacity never exceeded')
