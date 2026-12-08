pipeline {
    agent any

    triggers {
        cron('''TZ=Europe/Moscow
0 5 * * *''')
    }

    options {
        timestamps()
        timeout(time: 30, unit: 'MINUTES')
        disableConcurrentBuilds()
    }

    environment {
        PYTHONUNBUFFERED = '1'
        PLAYWRIGHT_BROWSERS_PATH = '/var/lib/jenkins/cache/ms-playwright'
        PIP_CACHE_DIR = '/var/lib/jenkins/cache/pip'
    }

    stages {
        stage('Locate package') {
            steps {
                script {
                    env.TEST_PROJECT_DIR = fileExists('addresska2_search/pytest.ini') ? 'addresska2_search' : '.'
                }
                sh 'echo "Addresska 2 test package: ${TEST_PROJECT_DIR}"'
            }
        }

        stage('Install dependencies') {
            steps {
                dir("${env.TEST_PROJECT_DIR}") {
                    sh '''
                        mkdir -p "$PLAYWRIGHT_BROWSERS_PATH" "$PIP_CACHE_DIR" reports
                        rm -rf allure-results
                        rm -f reports/junit.xml
                        python3 -m venv .venv
                        .venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
                        .venv/bin/python -m playwright install chromium
                    '''
                }
            }
        }

        stage('Run Addresska 2 search') {
            steps {
                dir("${env.TEST_PROJECT_DIR}") {
                    withCredentials([string(credentialsId: 'browser_proxy_creds', variable: 'BROWSER_PROXY_CREDS')]) {
                        sh '''
                            .venv/bin/python -m pytest -c pytest.ini --confcutdir=. tests \
                                -vv --junitxml=reports/junit.xml --alluredir=allure-results \
                                --clean-alluredir
                        '''
                    }
                }
            }
        }
    }

    post {
        always {
            script {
                def projectDir = env.TEST_PROJECT_DIR ?: (fileExists('addresska2_search/pytest.ini') ? 'addresska2_search' : '.')
                def reportDir = projectDir == '.' ? 'reports' : "${projectDir}/reports"
                def resultsDir = projectDir == '.' ? 'allure-results' : "${projectDir}/allure-results"
                junit testResults: "${reportDir}/junit.xml", allowEmptyResults: true
                archiveArtifacts artifacts: "${reportDir}/**,${resultsDir}/**", allowEmptyArchive: true
                try {
                    allure includeProperties: false, jdk: '', results: [[path: resultsDir]]
                    echo 'Allure report published.'
                } catch (Exception e) {
                    echo "Allure publication skipped: ${e.getMessage()}"
                }

                def currentResult = currentBuild.currentResult ?: 'UNKNOWN'
                try {
                    withCredentials([
                        string(credentialsId: 'telegram_proxy_url', variable: 'TELEGRAM_PROXY_URL'),
                        string(credentialsId: 'telegram_proxy_auth_secret', variable: 'TELEGRAM_PROXY_AUTH_SECRET'),
                        string(credentialsId: 'tg_proxy_creds_survarius', variable: 'TELEGRAM_PROXY_CREDS')
                    ]) {
                        withEnv([
                            "CURRENT_RESULT=${currentResult}",
                            'JUNIT_PATH=reports/junit.xml'
                        ]) {
                            dir(projectDir) {
                                sh '.venv/bin/python notify_telegram.py'
                            }
                        }
                    }
                } catch (Exception e) {
                    echo "Telegram notification failed; build result is unchanged: ${e.getMessage()}"
                }
            }
        }
    }
}
