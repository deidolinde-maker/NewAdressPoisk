pipeline {
    agent any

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
                                -vv --junitxml=reports/junit.xml --alluredir=allure-results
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
            }
        }
    }
}
